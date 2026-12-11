import inspect
import logging
from datetime import datetime
from typing import Any, Callable, Coroutine, Optional
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import settings
from app.db.models import ReminderLog, ScheduleInstance
from app.db.session import async_session
from app.services.schedule import (
    get_current_time,
    get_effective_teacher_for_instance,
    get_or_create_instances_for_date,
)

logger = logging.getLogger("substiq.reminders")


def create_reminder_keyboard(log_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Yes, I'm on it", callback_data=f"rem:{log_id}:ack")],
    ])


async def _dispatch_reminder(
    bot_send_message_fn: Optional[Callable[..., Coroutine[Any, Any, Any]]],
    chat_id: int,
    msg: str,
    reply_markup: InlineKeyboardMarkup,
    teacher_name: str,
) -> None:
    if not bot_send_message_fn:
        logger.info(f"[SIMULATED TELEGRAM SEND] To chat {chat_id} ({teacher_name}): {msg}")
        return
    try:
        sig = inspect.signature(bot_send_message_fn)
        if "reply_markup" in sig.parameters:
            await bot_send_message_fn(chat_id, msg, reply_markup=reply_markup)
        else:
            await bot_send_message_fn(chat_id, msg)
    except Exception as err:
        logger.error(f"Error dispatching Telegram message to {chat_id}: {err}")


def format_reminder_message(
    period: int,
    start_time: str,
    class_name: str,
    subject: str,
    is_covering: bool,
    covering_for_name: Optional[str] = None,
    room: Optional[str] = None,
    is_followup: bool = False,
) -> str:
    """Format the period notification according to F3 specification."""
    room_str = f" • Room {room}" if room else ""
    header = "⏰ *Reminder Follow-up*" if is_followup else "🔔 *Class Reminder*"
    cov_line = f"\n🔄 _Covering for {covering_for_name}_" if (is_covering and covering_for_name) else ""
    return (
        f"{header}\n\n"
        f"*Period {period}* starting at `{start_time}`\n"
        f"*{subject}*\n"
        f"{class_name}{room_str}{cov_line}\n\n"
        f"Tap *Yes* below to confirm."
    )


async def check_and_send_reminders(
    bot_send_message_fn: Optional[Callable[[int, str], Coroutine[Any, Any, None]]] = None,
) -> int:
    """
    Evaluates current time against upcoming slots and sends notifications.
    Returns the count of reminders sent in this tick.
    """
    now = get_current_time()
    today = now.date()
    sent_count = 0

    async with async_session() as session:
        instances = await get_or_create_instances_for_date(session, today)
        if not instances:
            return 0

        # Query existing reminder logs for today's instances to prevent duplicate sends
        instance_ids = [inst.id for inst in instances]
        log_res = await session.execute(
            select(ReminderLog.schedule_instance_id, ReminderLog.teacher_id).where(
                ReminderLog.schedule_instance_id.in_(instance_ids)
            )
        )
        sent_set = set(log_res.all())  # Set of (instance_id, teacher_id) tuples

        lead_seconds = settings.REMINDER_LEAD_MINUTES * 60

        for inst in instances:
            slot = inst.master_slot
            # Parse slot start time
            try:
                parts = slot.start_time.split(":")
                sh, sm = int(parts[0]), int(parts[1])
                slot_start_dt = datetime(
                    today.year, today.month, today.day, sh, sm, tzinfo=settings.timezone
                )
            except Exception as e:
                logger.error(f"Failed to parse slot start_time '{slot.start_time}': {e}")
                continue

            delta = (slot_start_dt - now).total_seconds()

            # Rule: Must not be in the past (delta >= 0) and within lead window (delta <= lead_seconds)
            if 0 <= delta <= lead_seconds:
                eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(session, inst)

                # Teacher must be registered on Telegram
                if not eff_teacher.telegram_chat_id:
                    continue

                # Idempotency check: Ensure no reminder already sent for this slot & teacher
                if (inst.id, eff_teacher.id) in sent_set:
                    continue

                # Record in reminder_log first to get log_id for the Yes button
                log_entry = ReminderLog(
                    schedule_instance_id=inst.id,
                    teacher_id=eff_teacher.id,
                    sent_at=now,
                    acknowledged=False,
                    follow_up_count=0,
                )
                session.add(log_entry)
                await session.flush()

                # Build reminder text
                msg = format_reminder_message(
                    period=slot.period,
                    start_time=slot.start_time,
                    class_name=slot.class_name,
                    subject=slot.subject,
                    is_covering=is_covering,
                    covering_for_name=covering_for.name if covering_for else None,
                    room=slot.room,
                )

                await _dispatch_reminder(
                    bot_send_message_fn,
                    eff_teacher.telegram_chat_id,
                    msg,
                    create_reminder_keyboard(log_entry.id),
                    eff_teacher.name,
                )

                sent_set.add((inst.id, eff_teacher.id))
                sent_count += 1

        # Snooze / follow-up check: re-remind once after REMINDER_SNOOZE_MINUTES if not acknowledged
        snooze_seconds = settings.REMINDER_SNOOZE_MINUTES * 60
        pending_res = await session.execute(
            select(ReminderLog)
            .options(
                selectinload(ReminderLog.instance).selectinload(ScheduleInstance.master_slot),
                selectinload(ReminderLog.teacher),
            )
            .where(
                ReminderLog.schedule_instance_id.in_(instance_ids),
                ReminderLog.acknowledged.is_(False),
                ReminderLog.follow_up_count == 0,
            )
        )
        for log_entry in pending_res.scalars().all():
            teacher = log_entry.teacher
            inst = log_entry.instance
            slot = inst.master_slot if inst else None
            if not teacher or not teacher.telegram_chat_id or not slot:
                continue

            sent_at = log_entry.sent_at
            if sent_at.tzinfo is None:
                sent_at = sent_at.replace(tzinfo=settings.timezone)
            else:
                sent_at = sent_at.astimezone(settings.timezone)

            elapsed = (now - sent_at).total_seconds()
            try:
                eh, em = map(int, slot.end_time.split(":"))
                slot_end_dt = datetime(today.year, today.month, today.day, eh, em, tzinfo=settings.timezone)
            except Exception:
                slot_end_dt = now

            if elapsed >= snooze_seconds and now < slot_end_dt:
                eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(session, inst)
                if eff_teacher.id != teacher.id:
                    continue
                msg = format_reminder_message(
                    period=slot.period,
                    start_time=slot.start_time,
                    class_name=slot.class_name,
                    subject=slot.subject,
                    is_covering=is_covering,
                    covering_for_name=covering_for.name if covering_for else None,
                    room=slot.room,
                    is_followup=True,
                )
                await _dispatch_reminder(
                    bot_send_message_fn,
                    teacher.telegram_chat_id,
                    msg,
                    create_reminder_keyboard(log_entry.id),
                    teacher.name,
                )
                log_entry.follow_up_count += 1
                sent_count += 1

        if sent_count > 0:
            await session.commit()
            logger.info(f"Dispatched {sent_count} period reminder(s) at {now.isoformat()}")

    return sent_count
