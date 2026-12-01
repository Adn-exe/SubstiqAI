from datetime import date, datetime, timezone
import logging
from typing import Any, Dict
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.agent.llm import draft_message_with_llm, parse_intent_with_llm
from app.agent.state import SubState
from app.bot.sender import send_telegram_message
from app.db.models import ScheduleInstance, Substitution, Teacher
from app.db.session import async_session
from app.services.availability import find_available_candidates_for_slot
from app.services.ranking import rank_candidates_for_substitution
from app.services.schedule import get_current_time, get_or_create_instances_for_date

logger = logging.getLogger("substiq.agent.nodes")


async def parse_intent_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 1: Extract target date, periods, reason, and confidence using LLM/fallback."""
    now = get_current_time()
    today = now.date()
    weekday = now.strftime("%A")

    parsed = await parse_intent_with_llm(
        raw_message=state["raw_message"],
        current_date=today,
        current_weekday=weekday,
    )

    return {
        "parsed": parsed.model_dump(),
        "status": "needs_clarification" if parsed.needs_clarification else "intent_parsed",
    }


async def ask_clarification_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 2: Send clarification question to requester."""
    q = state["parsed"].get("clarification_question") or "Could you clarify which period and date you need covered?"
    chat_id = state.get("requester_chat_id")
    if chat_id:
        await send_telegram_message(chat_id, f"🤔 {q}")

    return {
        "status": "awaiting_clarification",
    }


async def resolve_instances_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 3: Deterministically match requested periods to actual classes of the requester."""
    parsed = state["parsed"]
    date_str = parsed.get("target_date")
    if not date_str:
        return {"status": "failed", "error_message": "Missing target date"}

    try:
        target_date = date.fromisoformat(date_str)
    except ValueError:
        return {"status": "failed", "error_message": "Invalid target date format"}
    requester_id = state["requester_id"]

    async with async_session() as session:
        instances = await get_or_create_instances_for_date(session, target_date)
        my_instances = [inst for inst in instances if inst.master_slot.teacher_id == requester_id]

        if not my_instances:
            chat_id = state.get("requester_chat_id")
            if chat_id:
                await send_telegram_message(
                    chat_id,
                    f"ℹ️ You do not have any scheduled classes on {target_date.strftime('%A, %d %B %Y')}.",
                )
            return {"status": "no_instances_found", "affected_instances": []}

        # Filter by periods if specified
        target_periods = set(parsed.get("periods", []))
        matched = []
        for inst in my_instances:
            slot = inst.master_slot
            if not target_periods or slot.period in target_periods:
                matched.append({
                    "instance_id": inst.id,
                    "master_slot_id": slot.id,
                    "period": slot.period,
                    "start_time": slot.start_time,
                    "end_time": slot.end_time,
                    "class_name": slot.class_name,
                    "subject": slot.subject,
                })

        if not matched:
            chat_id = state.get("requester_chat_id")
            if chat_id:
                periods_str = ", ".join(str(p) for p in sorted(target_periods))
                await send_telegram_message(
                    chat_id,
                    f"ℹ️ You do not have classes scheduled during Period(s) {periods_str} on {target_date.strftime('%A, %d %B')}.",
                )
            return {"status": "no_instances_found", "affected_instances": []}

        return {
            "affected_instances": matched,
            "status": "instances_resolved",
        }


async def find_candidates_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 4: Identify faculty who are free, registered, and eligible."""
    affected = state["affected_instances"]
    if not affected:
        return {"status": "failed", "error_message": "No affected instances"}

    target_inst = affected[0]  # First period to cover
    target_date = date.fromisoformat(state["parsed"]["target_date"])

    async with async_session() as session:
        available_teachers = await find_available_candidates_for_slot(
            session=session,
            target_date=target_date,
            period=target_inst["period"],
            requester_id=state["requester_id"],
        )

        requester = (
            await session.execute(
                select(Teacher).where(Teacher.id == state["requester_id"])
            )
        ).scalar_one()

        ranked = await rank_candidates_for_substitution(
            session=session,
            candidates=available_teachers,
            requester=requester,
            target_subject=target_inst["subject"],
            target_date=target_date,
        )

        candidates_data = [
            {
                "teacher_id": rc.teacher_id,
                "name": rc.name,
                "department": rc.department,
                "chat_id": rc.chat_id,
                "score": rc.score,
                "explanation": rc.explanation,
            }
            for rc in ranked
        ]

        if not candidates_data:
            return {"status": "no_candidates_found", "candidates": []}

        return {
            "candidates": candidates_data,
            "current_candidate_index": 0,
            "status": "candidates_found",
        }


async def draft_message_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 5: Draft polite candidate request using LLM."""
    candidates = state["candidates"]
    curr_idx = state.get("current_candidate_index", 0)
    if curr_idx >= len(candidates):
        return {"status": "candidates_exhausted"}

    target_slot = state["affected_instances"][0]
    target_date = date.fromisoformat(state["parsed"]["target_date"])
    date_str = target_date.strftime("%A, %d %B %Y")

    draft = await draft_message_with_llm(
        requester_name=state["requester_name"],
        date_str=date_str,
        period=target_slot["period"],
        start_time=target_slot["start_time"],
        end_time=target_slot["end_time"],
        class_name=target_slot["class_name"],
        subject=target_slot["subject"],
        reason=state["parsed"].get("reason", "Personal unavailability"),
    )

    return {
        "draft_message": draft,
        "status": "draft_created",
    }


async def human_approval_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """
    Node 6: Pause via interrupt() for requester (or admin) approval.
    Telegram callback handler will deliver Command(resume=...) to resume.
    """
    curr_idx = state.get("current_candidate_index", 0)
    candidate = state["candidates"][curr_idx]
    alternates = [c["name"] for c in state["candidates"][curr_idx + 1 : curr_idx + 3]]
    target_slot = state["affected_instances"][0]
    date_str = state["parsed"]["target_date"]

    approval_payload = {
        "type": "requester_approval",
        "requester_id": state["requester_id"],
        "candidate": candidate,
        "alternates": alternates,
        "draft_message": state["draft_message"],
        "slot_info": f"Period {target_slot['period']} ({target_slot['start_time']}-{target_slot['end_time']}): {target_slot['class_name']} {target_slot['subject']}",
        "date_str": date_str,
    }

    # Interrupt and wait for resume payload from Telegram callback
    resume_data = interrupt(approval_payload)

    action = resume_data.get("action", "approve") if isinstance(resume_data, dict) else str(resume_data)
    edited_text = resume_data.get("edited_text") if isinstance(resume_data, dict) else None

    if action == "edit" and edited_text:
        return {
            "approval": resume_data,
            "draft_message": edited_text,
            "status": "draft_edited",
        }
    elif action == "switch":
        new_idx = curr_idx + 1
        return {
            "approval": resume_data,
            "current_candidate_index": new_idx,
            "status": "candidate_switched",
        }
    elif action == "cancel":
        return {
            "approval": resume_data,
            "status": "cancelled",
        }

    return {
        "approval": resume_data,
        "status": "approved",
    }


async def notify_candidate_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 7: Create substitution record, dispatch message to candidate, pause waiting for response."""
    curr_idx = state.get("current_candidate_index", 0)
    candidate = state["candidates"][curr_idx]
    target_slot = state["affected_instances"][0]

    async with async_session() as session:
        # Create substitution row with 'awaiting_candidate'
        sub = Substitution(
            schedule_instance_id=target_slot["instance_id"],
            original_teacher_id=state["requester_id"],
            substitute_teacher_id=candidate["teacher_id"],
            status="awaiting_candidate",
        )
        session.add(sub)
        await session.commit()
        sub_id = sub.id

    candidate_payload = {
        "type": "candidate_response",
        "substitution_id": sub_id,
        "candidate_id": candidate["teacher_id"],
        "draft_message": state["draft_message"],
        "slot": target_slot,
    }

    # Interrupt waiting for candidate Accept / Decline
    candidate_decision = interrupt(candidate_payload)

    decision_str = (
        candidate_decision.get("decision", "accept")
        if isinstance(candidate_decision, dict)
        else str(candidate_decision)
    )

    return {
        "substitution_id": sub_id,
        "candidate_response": decision_str,
        "status": "candidate_responded",
    }


async def finalize_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 8: Finalize database state upon candidate decision."""
    decision = state.get("candidate_response", "accept")
    sub_id = state.get("substitution_id")
    curr_idx = state.get("current_candidate_index", 0)
    candidate = state["candidates"][curr_idx]
    target_slot = state["affected_instances"][0]

    async with async_session() as session:
        sub = (await session.execute(select(Substitution).where(Substitution.id == sub_id))).scalar_one()
        inst = (
            await session.execute(
                select(ScheduleInstance)
                .options(selectinload(ScheduleInstance.master_slot))
                .where(ScheduleInstance.id == target_slot["instance_id"])
            )
        ).scalar_one()

        if decision == "accept":
            # Section 10 Edge Case: re-verify candidate didn't become busy before confirming
            still_available = await find_available_candidates_for_slot(
                session=session,
                target_date=inst.date,
                period=inst.master_slot.period,
                requester_id=state["requester_id"],
            )
            still_free_ids = {t.id for t in still_available}
            if inst.status == "substituted" or candidate["teacher_id"] not in still_free_ids:
                sub.status = "declined"
                sub.decided_at = datetime.now(timezone.utc)
                await session.commit()
                if candidate.get("chat_id"):
                    await send_telegram_message(
                        candidate["chat_id"],
                        "⚠️ This slot is no longer available or conflicts with another confirmed period on your schedule.",
                    )
                return {
                    "current_candidate_index": curr_idx + 1,
                    "status": "candidate_declined",
                }

            sub.status = "accepted"
            sub.decided_at = datetime.now(timezone.utc)
            inst.status = "substituted"
            await session.commit()

            # Confirmations
            if state.get("requester_chat_id"):
                await send_telegram_message(
                    state["requester_chat_id"],
                    f"✅ *Cover Confirmed!*\n\n*{candidate['name']}* has accepted to cover your class ({target_slot['class_name']} {target_slot['subject']}). Your timetable and reminders have been updated.",
                )
            if candidate.get("chat_id"):
                await send_telegram_message(
                    candidate["chat_id"],
                    f"✅ *Cover Confirmed!*\n\nYou are confirmed to cover *{target_slot['class_name']} {target_slot['subject']}* for *{state['requester_name']}*. You will receive a reminder 5 minutes before class.",
                )

            return {"status": "completed"}
        else:
            # Candidate declined or timed out
            sub.status = "declined"
            sub.decided_at = datetime.now(timezone.utc)
            await session.commit()

            new_idx = curr_idx + 1
            return {
                "current_candidate_index": new_idx,
                "status": "candidate_declined",
            }


async def escalate_node(state: SubState, config: RunnableConfig) -> Dict[str, Any]:
    """Node 9: Alert requester and admin when all candidates decline or none are found."""
    chat_id = state.get("requester_chat_id")
    target_slot = state["affected_instances"][0] if state.get("affected_instances") else {}
    if chat_id:
        await send_telegram_message(
            chat_id,
            f"⚠️ *No Substitute Available*:\nAll eligible faculty candidates are either unavailable or declined to cover Period {target_slot.get('period', '')}. Please contact the college coordinator directly.",
        )
    return {"status": "escalated"}
