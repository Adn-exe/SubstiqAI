from datetime import date, timedelta
import uuid
import pytest
from langgraph.types import Command
from sqlalchemy import select

from app.agent.graph import get_graph
from app.agent.llm import deterministic_intent_fallback
from app.agent.state import SubState
from app.db.models import ScheduleInstance, Substitution, Teacher
from app.db.session import async_session, init_db
from app.services.ranking import rank_candidates_for_substitution
from app.services.schedule import get_effective_teacher_for_instance, get_or_create_instances_for_date
from app.services.timetable_import import import_timetable_excel
from seed.make_seed import generate_sample_workbook


@pytest.fixture(autouse=True)
async def setup_db_and_seed():
    await init_db()
    sample_bytes = generate_sample_workbook()
    async with async_session() as session:
        await import_timetable_excel(session, sample_bytes)
        # Register teachers so they have telegram_chat_ids
        teachers = (await session.execute(select(Teacher))).scalars().all()
        for idx, t in enumerate(teachers):
            t.telegram_chat_id = 100000 + idx
        await session.commit()


@pytest.mark.asyncio
async def test_deterministic_intent_parsing():
    base_date = date(2026, 11, 23)  # Monday
    prompt = "I am unwell tomorrow, can someone please cover my period 2 class?"
    parsed = deterministic_intent_fallback(prompt, base_date)

    assert parsed.target_date == (base_date + timedelta(days=1)).isoformat()
    assert 2 in parsed.periods
    assert "Unwell" in parsed.reason
    assert parsed.needs_clarification is False


@pytest.mark.asyncio
async def test_candidate_ranking_formula():
    target_date = date(2026, 11, 23)  # Monday
    async with async_session() as session:
        t01 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T01"))).scalar_one()  # CSE, Maths;DSA;Python
        t03 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T03"))).scalar_one()  # CSE, Maths;Algorithms
        t05 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T05"))).scalar_one()  # ECE, Maths;Signals
        t06 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T06"))).scalar_one()  # ECE, Digital Electronics;VLSI

        candidates = [t03, t05, t06]
        ranked = await rank_candidates_for_substitution(
            session=session,
            candidates=candidates,
            requester=t01,
            target_subject="Maths",
            target_date=target_date,
        )

        # T03: +3 (Maths) +1 (CSE dept) = 4
        # T05: +3 (Maths) +0 (ECE dept) = 3
        # T06: +0 (No Maths) +0 (ECE dept) = 0
        assert ranked[0].teacher.id == t03.id
        assert ranked[0].score == 4
        assert ranked[1].teacher.id == t05.id
        assert ranked[1].score == 3
        assert ranked[2].teacher.id == t06.id
        assert ranked[2].score == 0


@pytest.mark.asyncio
async def test_end_to_end_agent_interruption_and_finalization():
    """
    Validates the 50% Milestone:
    Plain-English request -> agent pauses at human_approval -> approve ->
    agent pauses at candidate -> accept -> schedule instance marked substituted ->
    effective teacher becomes substitute.
    """
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    async with async_session() as session:
        t01 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T01"))).scalar_one()
        requester_id = t01.id
        requester_name = t01.name
        requester_chat_id = t01.telegram_chat_id

    initial_state: SubState = {
        "requester_id": requester_id,
        "requester_name": requester_name,
        "requester_chat_id": requester_chat_id,
        "raw_message": "I'm sick on Monday, can someone please cover my 1st period class?",
        "current_candidate_index": 0,
        "status": "started",
    }

    graph = await get_graph()

    # Step 1: Run graph until first interrupt (human_approval)
    await graph.ainvoke(initial_state, config=config)

    state_snap = await graph.aget_state(config)
    # Graph should be paused at human_approval or notify_candidate (has pending tasks)
    assert len(state_snap.tasks) > 0, f"Expected interrupted tasks, got next={state_snap.next}"

    curr_vals = state_snap.values
    assert len(curr_vals["candidates"]) > 0
    top_candidate = curr_vals["candidates"][0]

    # Step 2: Requester approves
    await graph.ainvoke(Command(resume={"action": "approve"}), config=config)

    # Step 3: Graph should now be paused waiting for candidate response
    state_snap2 = await graph.aget_state(config)
    assert len(state_snap2.tasks) > 0
    assert len(state_snap2.tasks[0].interrupts) > 0
    candidate_interrupt = state_snap2.tasks[0].interrupts[0].value
    assert candidate_interrupt.get("substitution_id") is not None
    assert candidate_interrupt.get("type") == "candidate_response"

    # Step 4: Candidate accepts
    await graph.ainvoke(Command(resume={"decision": "accept"}), config=config)

    # Step 5: Graph completes
    final_snap = await graph.aget_state(config)
    assert final_snap.values.get("status") == "completed"

    # Step 6: Verify database state
    sub_id = final_snap.values["substitution_id"]
    async with async_session() as session:
        sub_row = (await session.execute(select(Substitution).where(Substitution.id == sub_id))).scalar_one()
        assert sub_row.status == "accepted"
        assert sub_row.substitute_teacher_id == top_candidate["teacher_id"]

        inst_row = (await session.execute(select(ScheduleInstance).where(ScheduleInstance.id == sub_row.schedule_instance_id))).scalar_one()
        assert inst_row.status == "substituted"

        # Verify effective teacher rule
        eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(session, inst_row)
        assert eff_teacher.id == top_candidate["teacher_id"]
        assert is_covering is True
        assert covering_for.id == requester_id
