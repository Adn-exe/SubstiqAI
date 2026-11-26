import logging
from datetime import datetime, timedelta, timezone
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes
from sqlalchemy import select

from app.db.models import SubRequest, Substitution, Teacher
from app.db.session import async_session
from app.services.schedule import get_current_time, get_teacher_schedule_for_date
from app.bot.messages import (
    format_help_message,
    format_schedule_message,
    format_welcome_message,
)

logger = logging.getLogger("substiq.bot")


async def get_teacher_by_chat_id(chat_id: int) -> tuple[AsyncSession, Teacher | None]:
    session = async_session()
    res = await session.execute(
        select(Teacher).where(Teacher.telegram_chat_id == chat_id)
    )
    teacher = res.scalars().first()
    return session, teacher


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    code = context.args[0].strip().upper() if context.args else None

    async with async_session() as session:
        if code:
            # Look up teacher by registration code
            res = await session.execute(
                select(Teacher).where(Teacher.registration_code == code)
            )
            teacher = res.scalars().first()

            if not teacher:
                await update.message.reply_text(
                    "❌ *Invalid registration code*.\nPlease check with your college coordinator or verify the link provided on the admin dashboard.",
                    parse_mode=ParseMode.MARKDOWN,
                )
                return

            # Check if code is already claimed by another chat
            if teacher.telegram_chat_id and teacher.telegram_chat_id != chat_id:
                await update.message.reply_text(
                    "⚠️ *Registration Conflict*:\nThis code has already been registered to another Telegram account. If you believe this is an error, please contact your coordinator.",
                    parse_mode=ParseMode.MARKDOWN,
                )
                return

            # Bind chat_id
            teacher.telegram_chat_id = chat_id
            teacher.registered_at = datetime.now(timezone.utc)
            await session.commit()

            logger.info(f"Registered teacher {teacher.name} ({teacher.teacher_code}) with chat_id {chat_id}")
            await update.message.reply_text(
                format_welcome_message(teacher),
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        # No code provided - check if already registered
        res = await session.execute(
            select(Teacher).where(Teacher.telegram_chat_id == chat_id)
        )
        teacher = res.scalars().first()

        if teacher:
            await update.message.reply_text(
                f"Hello *{teacher.name}*! You are already registered with SubstiqAI.\n\n"
                f"Type /today to view today's periods or message me to request a substitute.",
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            await update.message.reply_text(
                "👋 Welcome to *SubstiqAI*!\n\n"
                "To connect your account, please click the registration link provided to you by your college coordinator:\n"
                "`https://t.me/<bot>?start=YOUR_CODE`",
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

        target_date = get_current_time().date()
        schedule_items = await get_teacher_schedule_for_date(session, teacher.id, target_date)
        msg = format_schedule_message(teacher.name, target_date, schedule_items)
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
        msg = format_schedule_message(teacher.name, target_date, schedule_items)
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

        # Query pending/active substitutions where teacher is requester or candidate
        sub_res = await session.execute(
            select(Substitution)
            .where(
                (Substitution.original_teacher_id == teacher.id) |
                (Substitution.substitute_teacher_id == teacher.id)
            )
            .order_by(Substitution.created_at.desc())
            .limit(5)
        )
        subs = sub_res.scalars().all()

        if not subs:
            await update.message.reply_text(
                "ℹ️ You have no active or recent substitution requests.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        lines = ["📋 *Recent Substitution Status:*\n"]
        for s in subs:
            is_req = s.original_teacher_id == teacher.id
            role = "Requester" if is_req else "Substitute"
            lines.append(f"• Request #{s.id} ({role}): *{s.status.upper()}*")

        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)
