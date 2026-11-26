import logging
import uuid
from typing import Optional
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes
from langgraph.types import Command
from sqlalchemy import select

from app.agent.graph import get_graph
from app.agent.state import SubState
from app.db.models import SubRequest, Teacher
from app.db.session import async_session
from app.bot.sender import send_telegram_message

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


async def handle_agent_free_text_request(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Invoked when a registered teacher sends a plain text substitution request."""
    if not update.effective_chat or not update.message or not update.message.text:
        return

    chat_id = update.effective_chat.id
    raw_text = update.message.text.strip()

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

        thread_id = str(uuid.uuid4())

        sub_req = SubRequest(
            requester_teacher_id=teacher.id,
            raw_message=raw_text,
            thread_id=thread_id,
            state="active",
        )
        session.add(sub_req)
        await session.commit()

    await update.message.reply_text(
        "⏳ *Analyzing your request...*\nChecking timetable, eligibility, and fairness records...",
        parse_mode=ParseMode.MARKDOWN,
    )

    initial_state: SubState = {
        "requester_id": teacher.id,
        "requester_name": teacher.name,
        "requester_chat_id": chat_id,
        "raw_message": raw_text,
        "current_candidate_index": 0,
        "status": "started",
    }

    config = {"configurable": {"thread_id": thread_id}}
    graph = await get_graph()

    try:
        await graph.ainvoke(initial_state, config=config)

        state_snap = await graph.aget_state(config)
        next_nodes = state_snap.next

        if "human_approval" in next_nodes or state_snap.tasks:
            curr_state = state_snap.values
            curr_idx = curr_state.get("current_candidate_index", 0)
            candidates = curr_state.get("candidates", [])

            if curr_idx < len(candidates):
                candidate = candidates[curr_idx]
                alternates = [c["name"] for c in candidates[curr_idx + 1 : curr_idx + 3]]
                slot = curr_state["affected_instances"][0]

                card_text = (
                    f"📋 *Proposed Substitution for Approval*\n\n"
                    f"🎯 *Class:* Period {slot['period']} ({slot['start_time']} - {slot['end_time']}) • {slot['class_name']} ({slot['subject']})\n"
                    f"👤 *Candidate:* *{candidate['name']}* ({candidate['department']})\n"
                    f"📊 *Ranking:* {candidate['explanation']}\n"
                )
                if alternates:
                    card_text += f"👥 *Alternates:* {', '.join(alternates)}\n"

                card_text += (
                    f"\n✉️ *Drafted Request:*\n"
                    f"_{curr_state.get('draft_message', '')}_\n\n"
                    f"Please approve or select another candidate:"
                )

                reply_markup = create_approval_keyboard(thread_id)
                await update.message.reply_text(
                    card_text,
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=reply_markup,
                )

    except Exception as e:
        logger.error(f"Error executing agent workflow: {e}", exc_info=True)
        await update.message.reply_text(
            f"❌ An error occurred while processing your request: {e}\nPlease try using `/sub` or contact the admin."
        )


async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles inline button taps for Approvals and Candidate Accept/Decline."""
    query = update.callback_query
    if not query or not query.data:
        return

    await query.answer()
    data_parts = query.data.split(":")
    if len(data_parts) < 3:
        return

    kind, thread_id, action = data_parts[0], data_parts[1], data_parts[2]
    config = {"configurable": {"thread_id": thread_id}}
    graph = await get_graph()

    if kind == "appr":
        if action == "approve":
            await query.edit_message_text(
                "✅ *Proposal Approved!* Dispatching request to candidate faculty...",
                parse_mode=ParseMode.MARKDOWN,
            )

            await graph.ainvoke(Command(resume={"action": "approve"}), config=config)

            state_snap = await graph.aget_state(config)
            curr_state = state_snap.values
            curr_idx = curr_state.get("current_candidate_index", 0)
            candidate = curr_state["candidates"][curr_idx]

            cand_chat_id = candidate.get("chat_id")
            if cand_chat_id:
                slot = curr_state["affected_instances"][0]
                cand_msg = (
                    f"📩 *Substitution Request from {curr_state['requester_name']}*\n\n"
                    f"{curr_state.get('draft_message', '')}\n\n"
                    f"Class: Period {slot['period']} ({slot['start_time']} - {slot['end_time']})\n"
                    f"Subject: {slot['subject']} ({slot['class_name']})"
                )
                await send_telegram_message(
                    chat_id=cand_chat_id,
                    text=cand_msg,
                    reply_markup=create_candidate_keyboard(thread_id),
                )

        elif action == "switch":
            await query.edit_message_text("🔄 Switching to next candidate...")
            await graph.ainvoke(Command(resume={"action": "switch"}), config=config)

            state_snap = await graph.aget_state(config)
            curr_state = state_snap.values
            curr_idx = curr_state.get("current_candidate_index", 0)
            candidates = curr_state.get("candidates", [])

            if curr_idx < len(candidates):
                candidate = candidates[curr_idx]
                alternates = [c["name"] for c in candidates[curr_idx + 1 : curr_idx + 3]]
                slot = curr_state["affected_instances"][0]

                card_text = (
                    f"📋 *Alternative Candidate*\n\n"
                    f"🎯 *Class:* Period {slot['period']} ({slot['start_time']} - {slot['end_time']}) • {slot['class_name']} ({slot['subject']})\n"
                    f"👤 *Candidate:* *{candidate['name']}* ({candidate['department']})\n"
                    f"📊 *Ranking:* {candidate['explanation']}\n"
                )
                if alternates:
                    card_text += f"👥 *Alternates:* {', '.join(alternates)}\n"
                card_text += (
                    f"\n✉️ *Drafted Request:*\n"
                    f"_{curr_state.get('draft_message', '')}_\n\n"
                    f"Please approve or select another candidate:"
                )
                reply_markup = create_approval_keyboard(thread_id)
                await query.message.reply_text(card_text, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup)
            else:
                await query.message.reply_text("⚠️ No more candidate teachers available for this slot.")

        elif action == "cancel":
            await query.edit_message_text("❌ Substitution request cancelled.")
            await graph.ainvoke(Command(resume={"action": "cancel"}), config=config)

    elif kind == "cand":
        if action == "accept":
            await query.edit_message_text(
                "✅ *You accepted this substitution request.* Thank you! The schedule has been updated.",
                parse_mode=ParseMode.MARKDOWN,
            )
            await graph.ainvoke(Command(resume={"decision": "accept"}), config=config)

        elif action == "decline":
            await query.edit_message_text(
                "❌ You declined this request. The coordinator will contact another faculty member.",
                parse_mode=ParseMode.MARKDOWN,
            )
            await graph.ainvoke(Command(resume={"decision": "decline"}), config=config)
