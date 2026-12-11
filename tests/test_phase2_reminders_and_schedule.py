from datetime import date, datetime
import pytest
from sqlalchemy import select

from app.config import settings
from app.db.models import ReminderLog, ScheduleInstance, Substitution, Teacher
from app.db.session import async_session, init_db
from app.services.reminders import check_and_send_reminders
from app.services.schedule import (
    get_effective_teacher_for_instance,
    get_or_create_instances_for_date,
)
from seed.make_seed import generate_sample_workbook
from app.services.timetable_import import import_timetable_excel


@pytest.fixture(autouse=True)
async def setup_db_and_seed():
    await init_db()
    async with async_session() as session:
        await session.execute(ReminderLog.__table__.delete())
        await session.execute(Substitution.__table__.delete())
        await session.execute(ScheduleInstance.__table__.delete())
        await session.commit()
    sample_bytes = generate_sample_workbook()
    async with async_session() as session:
        await import_timetable_excel(session, sample_bytes)


@pytest.mark.asyncio
async def test_lazy_instance_creation():
    target_date = date(2026, 11, 23)  # Monday
    async with async_session() as session:
        instances1 = await get_or_create_instances_for_date(session, target_date)
        assert len(instances1) > 0
        count1 = len(instances1)

        # Call again on same date - should return exact same count and not duplicate
        instances2 = await get_or_create_instances_for_date(session, target_date)
        assert len(instances2) == count1


@pytest.mark.asyncio
async def test_effective_teacher_rule():
    target_date = date(2026, 11, 23)  # Monday
    async with async_session() as session:
        instances = await get_or_create_instances_for_date(session, target_date)
        first_inst = instances[0]

        # Case 1: Default - no substitution
        eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(session, first_inst)
        orig_teacher_id = first_inst.master_slot.teacher_id
        assert eff_teacher.id == orig_teacher_id
        assert is_covering is False
        assert covering_for is None

        # Fetch candidate teacher
        candidate = (
            await session.execute(
                select(Teacher).where(Teacher.id != orig_teacher_id)
            )
        ).scalars().first()

        # Case 2: Substitution created but pending_approval -> effective teacher still original
        sub_pending = Substitution(
            schedule_instance_id=first_inst.id,
            original_teacher_id=orig_teacher_id,
            substitute_teacher_id=candidate.id,
            status="pending_approval",
        )
        session.add(sub_pending)
        await session.commit()

        # Re-check
        eff_teacher, is_covering, _ = await get_effective_teacher_for_instance(session, first_inst)
        assert eff_teacher.id == orig_teacher_id
        assert is_covering is False

        # Case 3: Substitution accepted -> effective teacher becomes substitute
        sub_pending.status = "accepted"
        first_inst.status = "substituted"
        await session.commit()

        eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(session, first_inst)
        assert eff_teacher.id == candidate.id
        assert is_covering is True
        assert covering_for.id == orig_teacher_id


@pytest.mark.asyncio
async def test_reminder_lead_time_and_idempotency():
    target_date = date(2026, 11, 23)  # Monday
    # Monday Period 1 starts at 09:00:00
    # Simulate current time at 08:56:00 (4 minutes before, lead time is 5 minutes)
    simulated_now = datetime(2026, 11, 23, 8, 56, 0, tzinfo=settings.timezone)
    settings.FAKE_NOW = simulated_now.isoformat()

    sent_messages = []

    async def mock_send(chat_id: int, text: str):
        sent_messages.append({"chat_id": chat_id, "text": text})

    async with async_session() as session:
        # Register T05 (Mr. Ede Naveen, Monday Period 1 at 09:00) with chat_id
        t05 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T05"))).scalar_one()
        t05.telegram_chat_id = 111222333
        await session.commit()

    try:
        # First check: should find period 1 and send 1 reminder
        sent_count1 = await check_and_send_reminders(bot_send_message_fn=mock_send)
        assert sent_count1 >= 1
        assert any(msg["chat_id"] == 111222333 for msg in sent_messages)

        # Verify message text
        msg = next(m for m in sent_messages if m["chat_id"] == 111222333)
        assert "*Period 1* starting at `09:00`" in msg["text"]

        # Second check: simulated restart / next tick -> IDEMPOTENCY: should send 0 new reminders
        sent_messages.clear()
        sent_count2 = await check_and_send_reminders(bot_send_message_fn=mock_send)
        assert sent_count2 == 0
        assert len(sent_messages) == 0

    finally:
        settings.FAKE_NOW = None


@pytest.mark.asyncio
async def test_reminder_for_substituted_period_includes_covering():
    target_date = date(2026, 11, 23)  # Monday
    simulated_now = datetime(2026, 11, 23, 8, 57, 0, tzinfo=settings.timezone)
    settings.FAKE_NOW = simulated_now.isoformat()

    sent_messages = []

    async def mock_send(chat_id: int, text: str):
        sent_messages.append({"chat_id": chat_id, "text": text})

    async with async_session() as session:
        instances = await get_or_create_instances_for_date(session, target_date)
        first_inst = instances[0]  # T01 Period 1
        t01 = first_inst.master_slot.teacher

        # Register substitute T02
        t02 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T02"))).scalar_one()
        t02.telegram_chat_id = 444555666

        # Create accepted substitution
        sub = Substitution(
            schedule_instance_id=first_inst.id,
            original_teacher_id=t01.id,
            substitute_teacher_id=t02.id,
            status="accepted",
        )
        first_inst.status = "substituted"
        session.add(sub)
        await session.commit()

    try:
        sent_count = await check_and_send_reminders(bot_send_message_fn=mock_send)
        assert sent_count >= 1

        sub_msg = next(m for m in sent_messages if m["chat_id"] == 444555666)
        assert "covering for" in sub_msg["text"].lower()
        assert t01.name in sub_msg["text"]
    finally:
        settings.FAKE_NOW = None
