import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes
from sqlalchemy import select, update as sql_update
from sqlalchemy.exc import IntegrityError

from app.db.models import Substitution, Teacher
from app.db.session import async_session
from app.services.schedule import (
    get_current_time,
    get_free_periods_for_teacher,
    get_next_class_for_teacher,
    get_teacher_relieved_slots_for_date,
    get_teacher_schedule_for_date,
    get_upcoming_covers_for_teacher,
)
from app.bot.messages import (
    format_commands_overview,
    format_free_periods_message,
    format_help_message,
    format_mycovers_message,
    format_next_class_message,
    format_schedule_message,
    format_welcome_message,
)

logger = logging.getLogger("substiq.bot")


async def register_chat(update, session, code: str) -> None:
    chat = update.effective_chat
    if chat.type != "private":
        await update.message.reply_text("Open the registration link in a private chat with this bot.")
        return
    try:
        teacher = await session.scalar(
            sql_update(Teacher)
            .where(Teacher.registration_code == code, Teacher.telegram_chat_id.is_(None))
            .values(telegram_chat_id=chat.id, registered_at=datetime.now(timezone.utc))
            .returning(Teacher)
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        await update.message.reply_text("This Telegram account is already linked to another teacher.")
        return
    if teacher is None:
        teacher = await session.scalar(select(Teacher).where(
            Teacher.registration_code == code, Teacher.telegram_chat_id == chat.id
        ))
    if teacher is None:
        await update.message.reply_text("This registration link is invalid or already claimed. Ask your coordinator for help.")
        return
    await update.message.reply_text(format_welcome_message(teacher), parse_mode=ParseMode.MARKDOWN)


async def recovery_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type != "private":
        return
    password = secrets.token_urlsafe(18)
    async with async_session() as session:
        code = await session.scalar(
            sql_update(Teacher).where(Teacher.telegram_chat_id == chat.id)
            .values(recovery_password_hash=hashlib.sha256(password.encode()).hexdigest())
            .returning(Teacher.teacher_code)
        )
        await session.commit()
    if code is None:
        await update.message.reply_text("Link your Telegram account first using your registration link.")
        return
    await update.message.reply_text(
        f"Faculty code: {code}\nRecovery password: {password}\n\n"
        "Save this password somewhere private. To change accounts, select Change Telegram account "
        "on the SubstiqAI sign-in page. Running /recovery again replaces this password.",
        protect_content=True,
    )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    code = context.args[0].strip().upper() if context.args else None

    async with async_session() as session:
        if code:
            await register_chat(update, session, code)
            return

        # No code provided - check if already registered
        res = await session.execute(
            select(Teacher).where(Teacher.telegram_chat_id == chat_id)
        )
        teacher = res.scalars().first()

        if teacher:
            await update.message.reply_text(
                f"👋 Hello *{teacher.name}*! You are connected with *SubstiqAI*.\n\n"
                f"{format_commands_overview()}",
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            from app.config import settings
            await update.message.reply_text(
                "👋 Welcome to *SubstiqAI*!\n\n"
                "To connect your account, click the registration link provided by your coordinator, "
                "or *paste your registration link or code directly here*:\n"
                f"`https://t.me/{settings.TELEGRAM_BOT_USERNAME}?start=YOUR_CODE`",
                parse_mode=ParseMode.MARKDOWN,
            )


async def today_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    async with async_session() as session:
        res = await session.execute(
            select(Teacher).where(Teacher.telegram_chat_id == chat_id)
        )
        teacher = res.scalars().first()

        if not teacher:
            await update.message.reply_text(
                "⚠️ You are not registered yet. Please use the registration link provided by your coordinator.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        now = get_current_time()
        target_date = now.date()
        schedule_items = await get_teacher_schedule_for_date(session, teacher.id, target_date)
        relieved_items = await get_teacher_relieved_slots_for_date(session, teacher.id, target_date)
        msg = format_schedule_message(
            teacher.name,
            target_date,
            schedule_items,
            current_hhmm=now.strftime("%H:%M"),
            relieved_items=relieved_items,
        )
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def tomorrow_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    async with async_session() as session:
        res = await session.execute(
            select(Teacher).where(Teacher.telegram_chat_id == chat_id)
        )
        teacher = res.scalars().first()

        if not teacher:
            await update.message.reply_text(
                "⚠️ You are not registered yet. Please use the registration link provided by your coordinator.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        target_date = get_current_time().date() + timedelta(days=1)
        schedule_items = await get_teacher_schedule_for_date(session, teacher.id, target_date)
        relieved_items = await get_teacher_relieved_slots_for_date(session, teacher.id, target_date)
        msg = format_schedule_message(
            teacher.name,
            target_date,
            schedule_items,
            relieved_items=relieved_items,
        )
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            format_help_message(),
            parse_mode=ParseMode.MARKDOWN,
        )


async def mystatus_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    async with async_session() as session:
        res = await session.execute(
            select(Teacher).where(Teacher.telegram_chat_id == chat_id)
        )
        teacher = res.scalars().first()

        if not teacher:
            await update.message.reply_text(
                "⚠️ You are not registered yet.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        # Query recent substitutions where teacher is requester or candidate
        from sqlalchemy.orm import selectinload
        from app.db.models import ScheduleInstance

        sub_res = await session.execute(
            select(Substitution)
            .options(
                selectinload(Substitution.instance).selectinload(ScheduleInstance.master_slot),
                selectinload(Substitution.original_teacher),
                selectinload(Substitution.substitute_teacher),
            )
            .where(
                (Substitution.original_teacher_id == teacher.id) |
                (Substitution.substitute_teacher_id == teacher.id)
            )
            .order_by(Substitution.created_at.desc(), Substitution.id.desc())
            .limit(15)
        )
        all_subs = sub_res.scalars().all()

        # Deduplicate by schedule_instance_id: show only the latest status per class slot,
        # and never show stale awaiting/pending entries once a slot is accepted.
        seen_instances = set()
        subs = []
        for s in all_subs:
            if s.schedule_instance_id in seen_instances:
                continue
            if s.instance and s.instance.status == "substituted" and s.status in ("pending_approval", "awaiting_candidate"):
                continue
            seen_instances.add(s.schedule_instance_id)
            subs.append(s)
            if len(subs) >= 5:
                break

        if not subs:
            await update.message.reply_text(
                "ℹ️ You have no active or recent substitution requests.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        lines = ["📋 *Recent Substitution Requests*\n"]
        for s in subs:
            is_req = s.original_teacher_id == teacher.id
            role = "Requester" if is_req else "Substitute"
            badge = {"accepted": "✅", "declined": "❌", "cancelled": "🚫", "awaiting_candidate": "⏳"}.get(s.status, "•")
            slot = s.instance.master_slot if s.instance else None
            slot_line = f"Period {slot.period} • {slot.class_name} ({slot.subject})" if slot else f"Request #{s.id}"
            other_name = (s.substitute_teacher.name if is_req and s.substitute_teacher else s.original_teacher.name if not is_req and s.original_teacher else None)
            with_str = f" — _{other_name}_" if other_name else ""
            lines.append(
                f"{badge} *{slot_line}* ({role})\n"
                f"   Status: *{s.status.replace('_', ' ').title()}*{with_str}\n"
            )

        await update.message.reply_text("\n".join(lines).strip(), parse_mode=ParseMode.MARKDOWN)


async def nextclass_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    async with async_session() as session:
        teacher = (
            await session.execute(select(Teacher).where(Teacher.telegram_chat_id == chat_id))
        ).scalars().first()

        if not teacher:
            await update.message.reply_text(
                "⚠️ You are not registered yet. Please use the registration link provided by your coordinator.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        info = await get_next_class_for_teacher(session, teacher.id, get_current_time())
        await update.message.reply_text(
            format_next_class_message(teacher.name, info),
            parse_mode=ParseMode.MARKDOWN,
        )


async def free_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    async with async_session() as session:
        teacher = (
            await session.execute(select(Teacher).where(Teacher.telegram_chat_id == chat_id))
        ).scalars().first()

        if not teacher:
            await update.message.reply_text(
                "⚠️ You are not registered yet. Please use the registration link provided by your coordinator.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        target_date = get_current_time().date()
        free_periods = await get_free_periods_for_teacher(session, teacher.id, target_date)
        await update.message.reply_text(
            format_free_periods_message(teacher.name, target_date, free_periods),
            parse_mode=ParseMode.MARKDOWN,
        )


async def mycovers_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    async with async_session() as session:
        teacher = (
            await session.execute(select(Teacher).where(Teacher.telegram_chat_id == chat_id))
        ).scalars().first()

        if not teacher:
            await update.message.reply_text(
                "⚠️ You are not registered yet. Please use the registration link provided by your coordinator.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        covers = await get_upcoming_covers_for_teacher(session, teacher.id, get_current_time().date())
        await update.message.reply_text(
            format_mycovers_message(teacher.name, covers),
            parse_mode=ParseMode.MARKDOWN,
        )


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    async with async_session() as session:
        teacher = (
            await session.execute(select(Teacher).where(Teacher.telegram_chat_id == chat_id))
        ).scalars().first()

        if not teacher:
            await update.message.reply_text(
                "⚠️ You are not registered yet.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        from app.db.models import SubRequest

        active_reqs = (
            await session.execute(
                select(SubRequest).where(
                    SubRequest.requester_teacher_id == teacher.id,
                    SubRequest.state.in_(["active", "awaiting_clarification", "draft_created", "approved"]),
                )
            )
        ).scalars().all()

        pending_subs = (
            await session.execute(
                select(Substitution).where(
                    Substitution.original_teacher_id == teacher.id,
                    Substitution.status.in_(["pending_approval", "awaiting_candidate"]),
                )
            )
        ).scalars().all()

        if not active_reqs and not pending_subs:
            await update.message.reply_text(
                "ℹ️ You have no active or pending substitution requests to cancel.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        for req in active_reqs:
            req.state = "cancelled"
        for sub in pending_subs:
            sub.status = "cancelled"
            sub.decided_at = datetime.now(timezone.utc)
        await session.commit()

        await update.message.reply_text(
            f"❌ Cancelled *{len(active_reqs)}* active request(s) and *{len(pending_subs)}* pending substitution(s).",
            parse_mode=ParseMode.MARKDOWN,
        )
