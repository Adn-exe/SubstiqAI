import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import ContextTypes
from langgraph.types import Command
from sqlalchemy import select

from app.agent.graph import get_graph
from app.agent.llm import deterministic_intent_fallback, parse_intent_with_llm
from app.agent.state import SubState
from app.bot.handlers import free_command, mystatus_command, nextclass_command, register_chat
from app.bot.messages import format_commands_overview, format_schedule_message
from app.db.models import ReminderLog, ScheduleInstance, SubRequest, Teacher
from app.db.session import async_session
from app.bot.sender import current_chat_id, escape_markdown, send_teacher_message, send_telegram_message
from app.services.schedule import (
    get_current_time,
    get_or_create_instances_for_date,
    get_teacher_schedule_for_date,
)

logger = logging.getLogger("substiq.bot.callbacks")


def create_approval_keyboard(thread_id: str) -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton("✅ Approve & Send", callback_data=f"appr:{thread_id}:approve"),
            InlineKeyboardButton("✏️ Edit Message", callback_data=f"appr:{thread_id}:edit"),
        ],
        [
            InlineKeyboardButton("🔄 Pick Another", callback_data=f"appr:{thread_id}:switch"),
            InlineKeyboardButton("❌ Cancel", callback_data=f"appr:{thread_id}:cancel"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def create_candidate_keyboard(thread_id: str) -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton("✅ Accept", callback_data=f"cand:{thread_id}:accept"),
            InlineKeyboardButton("❌ Decline", callback_data=f"cand:{thread_id}:decline"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def _build_approval_card(
    curr_state: Dict[str, Any],
    thread_id: str,
    title: str = "📋 *Proposed Substitution for Approval*",
) -> Optional[Tuple[str, InlineKeyboardMarkup]]:
    curr_idx = curr_state.get("current_candidate_index", 0)
    curr_inst_idx = curr_state.get("current_instance_index", 0)
    candidates = curr_state.get("candidates", [])
    affected = curr_state.get("affected_instances", [])
    if curr_idx >= len(candidates) or curr_inst_idx >= len(affected):
        return None

    candidate = candidates[curr_idx]
    alternates = [escape_markdown(c["name"]) for c in candidates[curr_idx + 1 : curr_idx + 3]]
    slot = affected[curr_inst_idx]
    progress = f" *(Class {curr_inst_idx + 1} of {len(affected)})*" if len(affected) > 1 else ""

    card_text = (
        f"{title}{progress}\n\n"
        f"🎯 *Period {slot['period']}*  `{slot['start_time']} – {slot['end_time']}`\n"
        f"   {escape_markdown(slot['subject'])} • {escape_markdown(slot['class_name'])}\n\n"
        f"👤 *Candidate:* *{escape_markdown(candidate['name'])}* ({escape_markdown(candidate['department'])})\n"
        f"📊 *Match:* {escape_markdown(candidate['explanation'])}\n"
    )
    if alternates:
        card_text += f"👥 *Next in Queue:* {', '.join(alternates)}\n"

    draft_safe = escape_markdown(curr_state.get("draft_message", ""))
    card_text += (
        f"\n✉️ *Drafted Request*\n"
        f"_{draft_safe}_\n\n"
        f"Choose an action below:"
    )
    return card_text, create_approval_keyboard(thread_id)


async def handle_agent_free_text_request(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Invoked when a registered teacher sends a plain text substitution request."""
    if not update.effective_chat or not update.message or not update.message.text:
        return

    chat_id = update.effective_chat.id
    raw_text = update.message.text.strip()[:500]
    if not raw_text:
        return

    async with async_session() as session:
        t_res = await session.execute(
            select(Teacher).where(Teacher.telegram_chat_id == chat_id)
        )
        teacher = t_res.scalars().first()

        if not teacher:
            # Support pasting a t.me/...?start=CODE link or typing the registration code directly
            code_match = re.search(r"(?:[?&]start=|/start\s+)([A-Za-z0-9]{6,64})", raw_text)
            if not code_match and re.fullmatch(r"[A-Za-z0-9]{6,64}", raw_text):
                code_match = re.fullmatch(r"([A-Za-z0-9]{6,64})", raw_text)

            if code_match:
                await register_chat(update, session, code_match.group(1).upper())
                return

            await update.message.reply_text(
                "⚠️ You are not registered yet. Please click your registration link, or paste your link / registration code directly here.",
            )
            return

        # Check if teacher is replying with a custom edited proposal message
        edit_cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
        edit_req = (
            await session.execute(
                select(SubRequest)
                .where(
                    SubRequest.requester_teacher_id == teacher.id,
                    SubRequest.state == "awaiting_edit",
                    SubRequest.created_at >= edit_cutoff,
                )
                .order_by(SubRequest.created_at.desc())
                .limit(1)
            )
        ).scalars().first()
        if edit_req:
            edited_text = update.message.text.strip()[:600]
            edit_req.state = "active"
            await session.commit()
            edit_thread_id = edit_req.thread_id
        else:
            edit_thread_id = None

    if edit_thread_id:
        graph = await get_graph()
        config = {"configurable": {"thread_id": edit_thread_id}}
        await graph.ainvoke(
            Command(resume={"action": "edit", "edited_text": edited_text}),
            config=config,
        )
        new_snap = await graph.aget_state(config)
        card = _build_approval_card(new_snap.values, edit_thread_id, title="✏️ *Updated Proposal — Ready to Send*")
        if card:
            card_text, reply_markup = card
            await send_telegram_message(chat_id=chat_id, text=card_text, reply_markup=reply_markup)
        return

    try:
        await update.effective_chat.send_action(ChatAction.TYPING)
    except Exception:
        pass

    now = get_current_time()
    raw_lower = raw_text.lower()
    if "next class" in raw_lower or "upcoming class" in raw_lower:
        await nextclass_command(update, context)
        return
    if "free period" in raw_lower or "am i free" in raw_lower:
        await free_command(update, context)
        return

    # Instant zero-latency check for greetings, help, status, or schedule queries
    fast_intent = deterministic_intent_fallback(raw_text, now.date())
    if fast_intent.intent_type != "substitution_request":
        quick_intent = fast_intent
    else:
        quick_intent = await parse_intent_with_llm(
            raw_message=raw_text,
            current_date=now.date(),
            current_weekday=now.strftime("%A"),
        )

    if quick_intent.intent_type in ("greeting", "help_or_chat"):
        await send_telegram_message(
            chat_id=chat_id,
            text=(
                f"👋 Hi *{escape_markdown(teacher.name)}*! How can I help you today?\n\n"
                f"{format_commands_overview()}"
            ),
        )
        return

    if quick_intent.intent_type == "schedule_query":
        q_date = date.fromisoformat(quick_intent.target_date) if quick_intent.target_date else now.date()
        async with async_session() as session:
            items = await get_teacher_schedule_for_date(session, teacher.id, q_date)
        await send_telegram_message(
            chat_id=chat_id,
            text=format_schedule_message(teacher.name, q_date, items),
        )
        return

    if quick_intent.intent_type == "status_query":
        await mystatus_command(update, context)
        return

    async with async_session() as session:
        # Check for recent pending clarification to preserve multi-turn context
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
        prev_res = await session.execute(
            select(SubRequest)
            .where(
                SubRequest.requester_teacher_id == teacher.id,
                SubRequest.state == "awaiting_clarification",
                SubRequest.created_at >= cutoff,
            )
            .order_by(SubRequest.created_at.desc())
            .limit(1)
        )
        prev_req = prev_res.scalars().first()
        effective_text = raw_text
        if prev_req:
            effective_text = f"{prev_req.raw_message}. {raw_text}"[:500]
            prev_req.state = "superseded"
            await session.commit()

    # Check if this substitution request targets multiple classes (e.g. full-day leave or "period 1 and 2")
    multi_slots = []
    if not prev_req and quick_intent.intent_type == "substitution_request" and quick_intent.target_date and not quick_intent.needs_clarification:
        try:
            t_dt = date.fromisoformat(quick_intent.target_date)
            async with async_session() as session:
                day_instances = await get_or_create_instances_for_date(session, t_dt)
                req_periods = set(quick_intent.periods or [])
                multi_slots = [
                    inst.master_slot
                    for inst in day_instances
                    if inst.master_slot.teacher_id == teacher.id
                    and getattr(inst.master_slot, "is_substitutable", True)
                    and (not req_periods or inst.master_slot.period in req_periods)
                ]
                multi_slots.sort(key=lambda s: (s.period, s.start_time))
        except Exception:
            multi_slots = []

    if len(multi_slots) > 1:
        status_msg = await update.message.reply_text(
            f"⏳ *SubstiqAI Coordinator*\n"
            f"_Found {len(multi_slots)} classes on {date.fromisoformat(quick_intent.target_date).strftime('%A, %d %b')} — preparing proposals for each..._",
            parse_mode=ParseMode.MARKDOWN,
        )
        graph = await get_graph()
        base_parsed = quick_intent.model_dump()
        for idx, slot_obj in enumerate(multi_slots, start=1):
            slot_thread_id = str(uuid.uuid4())
            slot_parsed = dict(base_parsed)
            slot_parsed["periods"] = [slot_obj.period]
            slot_parsed["is_full_day"] = False

            async with async_session() as session:
                sr = SubRequest(
                    requester_teacher_id=teacher.id,
                    raw_message=f"{effective_text} (Period {slot_obj.period})",
                    parsed_json=json.dumps(slot_parsed),
                    thread_id=slot_thread_id,
                    state="active",
                )
                session.add(sr)
                await session.commit()
                sr_id = sr.id

            slot_state: SubState = {
                "requester_id": teacher.id,
                "requester_name": teacher.name,
                "requester_chat_id": chat_id,
                "raw_message": effective_text,
                "parsed": slot_parsed,
                "current_candidate_index": 0,
                "status": "started",
            }
            cfg = {"configurable": {"thread_id": slot_thread_id}}
            await graph.ainvoke(slot_state, config=cfg)
            snap = await graph.aget_state(cfg)
            async with async_session() as session:
                db_req = (await session.execute(select(SubRequest).where(SubRequest.id == sr_id))).scalar_one_or_none()
                if db_req:
                    db_req.state = snap.values.get("status", "active")
                    await session.commit()

            if "human_approval" in snap.next or snap.tasks:
                card = _build_approval_card(
                    snap.values,
                    slot_thread_id,
                    title=f"📋 *Proposed Substitution (Class {idx} of {len(multi_slots)})*",
                )
                if card:
                    card_text, reply_markup = card
                    await send_telegram_message(chat_id=chat_id, text=card_text, reply_markup=reply_markup)

        try:
            await status_msg.edit_text(
                f"📅 *Found {len(multi_slots)} classes on {date.fromisoformat(quick_intent.target_date).strftime('%A, %d %b %Y')}*\n"
                f"Review and approve each class proposal below:",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass
        return

    async with async_session() as session:
        thread_id = str(uuid.uuid4())
        sub_req = SubRequest(
            requester_teacher_id=teacher.id,
            raw_message=effective_text,
            thread_id=thread_id,
            state="active",
        )
        session.add(sub_req)
        await session.commit()
        sub_req_id = sub_req.id

    status_msg = await update.message.reply_text(
        "⏳ *SubstiqAI Coordinator*\n"
        "_Parsing request, checking timetable & ranking free faculty..._",
        parse_mode=ParseMode.MARKDOWN,
    )

    initial_state: SubState = {
        "requester_id": teacher.id,
        "requester_name": teacher.name,
        "requester_chat_id": chat_id,
        "raw_message": effective_text,
        "current_candidate_index": 0,
        "status": "started",
    }
    if not prev_req:
        initial_state["parsed"] = quick_intent.model_dump()

    config = {"configurable": {"thread_id": thread_id}}
    graph = await get_graph()

    try:
        await graph.ainvoke(initial_state, config=config)

        state_snap = await graph.aget_state(config)
        curr_state = state_snap.values
        next_nodes = state_snap.next

        # Persist SubRequest state and parsed payload
        async with async_session() as session:
            db_req = (await session.execute(select(SubRequest).where(SubRequest.id == sub_req_id))).scalar_one_or_none()
            if db_req:
                db_req.parsed_json = json.dumps(curr_state.get("parsed", {}))
                db_req.state = curr_state.get("status", "active")
                await session.commit()

        if "human_approval" in next_nodes or state_snap.tasks:
            card = _build_approval_card(curr_state, thread_id)
            if card:
                card_text, reply_markup = card
                try:
                    await status_msg.edit_text(
                        text=card_text,
                        parse_mode=ParseMode.MARKDOWN,
                        reply_markup=reply_markup,
                    )
                except Exception:
                    await status_msg.edit_text(text=card_text, reply_markup=reply_markup)
        else:
            # Dedicated node (clarification, no classes, or escalation) already replied; remove loader
            try:
                await status_msg.delete()
            except Exception:
                pass

    except Exception as e:
        logger.error(f"Error executing agent workflow: {e}", exc_info=True)
        async with async_session() as session:
            db_req = (await session.execute(select(SubRequest).where(SubRequest.id == sub_req_id))).scalar_one_or_none()
            if db_req:
                db_req.state = "failed"
                await session.commit()
        try:
            await status_msg.edit_text(
                "❌ Something went wrong while processing your request. Please try again or check /help."
            )
        except Exception:
            await update.message.reply_text(
                "❌ Something went wrong while processing your request. Please try again or check /help."
            )


async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles inline button taps for Approvals and Candidate Accept/Decline."""
    query = update.callback_query
    if not query or not query.data:
        return

    data_parts = query.data.split(":")
    if len(data_parts) < 3:
        await query.answer()
        return

    kind, thread_id, action = data_parts[0], data_parts[1], data_parts[2]
    if kind not in {"appr", "cand", "rem"}:
        await query.answer()
        return

    tapper_chat_id = update.effective_chat.id if update.effective_chat else None

    if kind == "rem" and action == "ack":
        try:
            log_id = int(thread_id)
        except ValueError:
            await query.answer()
            return
        async with async_session() as session:
            from sqlalchemy.orm import selectinload
            log_entry = (
                await session.execute(
                    select(ReminderLog)
                    .options(
                        selectinload(ReminderLog.teacher),
                        selectinload(ReminderLog.instance).selectinload(ScheduleInstance.master_slot),
                    )
                    .where(ReminderLog.id == log_id)
                )
            ).scalar_one_or_none()
            if not log_entry or not log_entry.teacher:
                await query.answer("⚠️ Reminder not found.", show_alert=True)
                return
            if tapper_chat_id != log_entry.teacher.telegram_chat_id:
                await query.answer("⛔ You are not authorized to confirm this reminder.", show_alert=True)
                return
            log_entry.acknowledged = True
            await session.commit()
            slot = log_entry.instance.master_slot if log_entry.instance else None
            slot_desc = f"Period {slot.period} ({slot.class_name} — {slot.subject})" if slot else "your class"
        await query.answer("Confirmed!")
        await query.edit_message_text(
            f"👍 *Confirmed!* Have a great class ({escape_markdown(slot_desc)}).",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    config = {"configurable": {"thread_id": thread_id}}
    graph = await get_graph()
    state_snap = await graph.aget_state(config)

    if not state_snap or not state_snap.values:
        await query.answer("⚠️ This request is no longer active.", show_alert=True)
        return

    curr_state = state_snap.values

    # Authorization checks
    if kind == "appr":
        if not tapper_chat_id or tapper_chat_id != await current_chat_id(curr_state.get("requester_id")):
            logger.warning(f"Unauthorized approval tap from chat {tapper_chat_id} for thread {thread_id}")
            await query.answer("⛔ You are not authorized to act on this request.", show_alert=True)
            return
    elif kind == "cand":
        curr_idx = curr_state.get("current_candidate_index", 0)
        candidates = curr_state.get("candidates", [])
        expected_chat_id = await current_chat_id(candidates[curr_idx]["teacher_id"]) if 0 <= curr_idx < len(candidates) else None
        if not tapper_chat_id or tapper_chat_id != expected_chat_id:
            logger.warning(f"Unauthorized candidate tap from chat {tapper_chat_id} for thread {thread_id}")
            await query.answer("⛔ This substitution request is assigned to another faculty member.", show_alert=True)
            return

    await query.answer()

    if kind == "appr":
        if action == "approve":
            await query.edit_message_text(
                "✅ *Proposal Approved!* Dispatching request to candidate faculty...",
                parse_mode=ParseMode.MARKDOWN,
            )

            await graph.ainvoke(Command(resume={"action": "approve"}), config=config)

            new_snap = await graph.aget_state(config)
            new_state = new_snap.values
            curr_idx = new_state.get("current_candidate_index", 0)
            candidate = new_state["candidates"][curr_idx]

            cand_chat_id = await current_chat_id(candidate["teacher_id"])
            if cand_chat_id:
                curr_inst_idx = new_state.get("current_instance_index", 0)
                slot = new_state["affected_instances"][curr_inst_idx]
                cand_msg = (
                    f"📩 *Substitution Request from {escape_markdown(new_state['requester_name'])}*\n\n"
                    f"{escape_markdown(new_state.get('draft_message', ''))}\n\n"
                    f"Class: Period {slot['period']} ({slot['start_time']} - {slot['end_time']})\n"
                    f"Subject: {escape_markdown(slot['subject'])} ({escape_markdown(slot['class_name'])})"
                )
                await send_telegram_message(
                    chat_id=cand_chat_id,
                    text=cand_msg,
                    reply_markup=create_candidate_keyboard(thread_id),
                )

        elif action == "edit":
            async with async_session() as session:
                db_req = (await session.execute(select(SubRequest).where(SubRequest.thread_id == thread_id))).scalar_one_or_none()
                if db_req:
                    db_req.state = "awaiting_edit"
                    await session.commit()
            keep_markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("↩️ Keep Original", callback_data=f"appr:{thread_id}:keep")],
            ])
            await query.edit_message_text(
                "✏️ *Edit Request Message*\n\n"
                "Type your custom message in the chat box below (up to 600 characters) and send it.\n"
                "I will update the proposal card before sending.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=keep_markup,
            )

        elif action == "keep":
            async with async_session() as session:
                db_req = (await session.execute(select(SubRequest).where(SubRequest.thread_id == thread_id))).scalar_one_or_none()
                if db_req:
                    db_req.state = "active"
                    await session.commit()
            card = _build_approval_card(curr_state, thread_id)
            if card:
                card_text, reply_markup = card
                try:
                    await query.edit_message_text(card_text, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup)
                except Exception:
                    await query.edit_message_text(card_text, reply_markup=reply_markup)

        elif action == "switch":
            await query.edit_message_text("🔄 Switching to next candidate...")
            await graph.ainvoke(Command(resume={"action": "switch"}), config=config)

            new_snap = await graph.aget_state(config)
            new_state = new_snap.values
            card = _build_approval_card(new_state, thread_id, title="📋 *Alternative Candidate*")
            if card:
                card_text, reply_markup = card
                await send_teacher_message(
                    teacher_id=new_state["requester_id"],
                    text=card_text,
                    reply_markup=reply_markup,
                )
            else:
                async with async_session() as session:
                    db_req = (await session.execute(select(SubRequest).where(SubRequest.thread_id == thread_id))).scalar_one_or_none()
                    if db_req:
                        db_req.state = "escalated"
                        await session.commit()
                slot = new_state["affected_instances"][0] if new_state.get("affected_instances") else {}
                await send_teacher_message(
                    teacher_id=new_state["requester_id"],
                    text=(
                        f"⚠️ *No Other Eligible Faculty Available*\n\n"
                        f"All remaining free registered faculty have been reviewed for *Period {slot.get('period', '')}* "
                        f"({escape_markdown(slot.get('class_name', ''))}). Please contact the department coordinator directly."
                    ),
                )

        elif action == "cancel":
            await query.edit_message_text("❌ Substitution request cancelled. No outreach was sent.")
            await graph.ainvoke(Command(resume={"action": "cancel"}), config=config)
            async with async_session() as session:
                db_req = (await session.execute(select(SubRequest).where(SubRequest.thread_id == thread_id))).scalar_one_or_none()
                if db_req:
                    db_req.state = "cancelled"
                    await session.commit()

    elif kind == "cand":
        if action == "accept":
            await query.edit_message_text(
                "✅ *Response Recorded!* Confirming schedule update...",
                parse_mode=ParseMode.MARKDOWN,
            )
            await graph.ainvoke(Command(resume={"decision": "accept"}), config=config)

            # If multi-period leave moved to next class, OR candidate had a conflict, send next proposal card
            new_snap = await graph.aget_state(config)
            new_state = new_snap.values
            if "human_approval" in new_snap.next or new_snap.tasks:
                is_next_class = new_state.get("current_instance_index", 0) > 0 and new_state.get("current_candidate_index", 0) == 0
                card_title = (
                    "📋 *Next Class Proposal*"
                    if is_next_class
                    else "⚠️ *Previous Candidate Had a Conflict — Next Candidate Proposed*"
                )
                card = _build_approval_card(
                    new_state,
                    thread_id,
                    title=card_title,
                )
                if card:
                    card_text, reply_markup = card
                    await send_teacher_message(
                        teacher_id=new_state["requester_id"],
                        text=card_text,
                        reply_markup=reply_markup,
                    )

        elif action == "decline":
            await query.edit_message_text(
                "❌ You declined this request. The coordinator will contact another faculty member.",
                parse_mode=ParseMode.MARKDOWN,
            )
            await graph.ainvoke(Command(resume={"decision": "decline"}), config=config)

            new_snap = await graph.aget_state(config)
            new_state = new_snap.values
            if "human_approval" in new_snap.next or new_snap.tasks:
                card = _build_approval_card(
                    new_state,
                    thread_id,
                    title="🔄 *Candidate Declined — Next Candidate Proposed*",
                )
                if card:
                    card_text, reply_markup = card
                    await send_teacher_message(
                        teacher_id=new_state["requester_id"],
                        text=card_text,
                        reply_markup=reply_markup,
                    )
