import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes
from langgraph.types import Command
from sqlalchemy import select

from app.agent.graph import get_graph
from app.agent.state import SubState
from app.db.models import SubRequest, Teacher
from app.db.session import async_session
from app.bot.sender import escape_markdown, send_telegram_message

logger = logging.getLogger("substiq.bot.callbacks")


def create_approval_keyboard(thread_id: str) -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton("✅ Approve & Send", callback_data=f"appr:{thread_id}:approve"),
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
    candidates = curr_state.get("candidates", [])
    affected = curr_state.get("affected_instances", [])
    if curr_idx >= len(candidates) or not affected:
        return None

    candidate = candidates[curr_idx]
    alternates = [escape_markdown(c["name"]) for c in candidates[curr_idx + 1 : curr_idx + 3]]
    slot = affected[0]

    card_text = (
        f"{title}\n\n"
        f"🎯 *Class:* Period {slot['period']} ({slot['start_time']} - {slot['end_time']}) • "
        f"{escape_markdown(slot['class_name'])} ({escape_markdown(slot['subject'])})\n"
        f"👤 *Candidate:* *{escape_markdown(candidate['name'])}* ({escape_markdown(candidate['department'])})\n"
        f"📊 *Ranking:* {escape_markdown(candidate['explanation'])}\n"
    )
    if alternates:
        card_text += f"👥 *Alternates:* {', '.join(alternates)}\n"

    draft_safe = escape_markdown(curr_state.get("draft_message", ""))
    card_text += (
        f"\n✉️ *Drafted Request:*\n"
        f"_{draft_safe}_\n\n"
        f"Please approve or select another candidate:"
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
            await update.message.reply_text(
                "⚠️ You are not registered yet. Please connect your account using the registration link.",
            )
            return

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

    await update.message.reply_text(
        "⏳ *Analyzing your request...*\nChecking timetable, eligibility, and fairness records...",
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
                await send_telegram_message(
                    chat_id=chat_id,
                    text=card_text,
                    reply_markup=reply_markup,
                )

    except Exception as e:
        logger.error(f"Error executing agent workflow: {e}", exc_info=True)
        async with async_session() as session:
            db_req = (await session.execute(select(SubRequest).where(SubRequest.id == sub_req_id))).scalar_one_or_none()
            if db_req:
                db_req.state = "failed"
                await session.commit()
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
    if kind not in {"appr", "cand"}:
        await query.answer()
        return

    tapper_chat_id = update.effective_chat.id if update.effective_chat else None
    config = {"configurable": {"thread_id": thread_id}}
    graph = await get_graph()
    state_snap = await graph.aget_state(config)

    if not state_snap or not state_snap.values:
        await query.answer("⚠️ This request is no longer active.", show_alert=True)
        return

    curr_state = state_snap.values

    # Authorization checks
    if kind == "appr":
        if tapper_chat_id != curr_state.get("requester_chat_id"):
            logger.warning(f"Unauthorized approval tap from chat {tapper_chat_id} for thread {thread_id}")
            await query.answer("⛔ You are not authorized to act on this request.", show_alert=True)
            return
    elif kind == "cand":
        curr_idx = curr_state.get("current_candidate_index", 0)
        candidates = curr_state.get("candidates", [])
        expected_chat_id = candidates[curr_idx].get("chat_id") if curr_idx < len(candidates) else None
        if tapper_chat_id != expected_chat_id:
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

            cand_chat_id = candidate.get("chat_id")
            if cand_chat_id:
                slot = new_state["affected_instances"][0]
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

        elif action == "switch":
            await query.edit_message_text("🔄 Switching to next candidate...")
            await graph.ainvoke(Command(resume={"action": "switch"}), config=config)

            new_snap = await graph.aget_state(config)
            new_state = new_snap.values
            card = _build_approval_card(new_state, thread_id, title="📋 *Alternative Candidate*")
            if card:
                card_text, reply_markup = card
                await send_telegram_message(
                    chat_id=new_state["requester_chat_id"],
                    text=card_text,
                    reply_markup=reply_markup,
                )
            else:
                await query.message.reply_text("⚠️ No more candidate teachers available for this slot.")

        elif action == "cancel":
            await query.edit_message_text("❌ Substitution request cancelled.")
            await graph.ainvoke(Command(resume={"action": "cancel"}), config=config)

    elif kind == "cand":
        if action == "accept":
            await query.edit_message_text(
                "✅ *Response Recorded!* Confirming schedule update...",
                parse_mode=ParseMode.MARKDOWN,
            )
            await graph.ainvoke(Command(resume={"decision": "accept"}), config=config)

            # If candidate became busy right before accepting, workflow may advance to next candidate
            new_snap = await graph.aget_state(config)
            new_state = new_snap.values
            if "human_approval" in new_snap.next or new_snap.tasks:
                card = _build_approval_card(
                    new_state,
                    thread_id,
                    title="⚠️ *Previous Candidate Had a Conflict — Next Candidate Proposed*",
                )
                if card and new_state.get("requester_chat_id"):
                    card_text, reply_markup = card
                    await send_telegram_message(
                        chat_id=new_state["requester_chat_id"],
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
                if card and new_state.get("requester_chat_id"):
                    card_text, reply_markup = card
                    await send_telegram_message(
                        chat_id=new_state["requester_chat_id"],
                        text=card_text,
                        reply_markup=reply_markup,
                    )
