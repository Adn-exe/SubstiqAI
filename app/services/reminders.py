import logging
from datetime import datetime, time
from typing import Any, Callable, Coroutine, Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import ReminderLog
from app.db.session import async_session
from app.services.schedule import (
    get_current_time,
    get_effective_teacher_for_instance,
    get_or_create_instances_for_date,
)

logger = logging.getLogger("substiq.reminders")


def format_reminder_message(
    period: int,
    start_time: str,
    class_name: str,
    subject: str,
    is_covering: bool,
    covering_for_name: Optional[str] = None,
) -> str:
    """Format the period notification according to F3 specification."""
    base = f"🔔 Period {period} starting at {start_time}: {class_name}, {subject}."
    if is_covering and covering_for_name:
        base += f" (covering for {covering_for_name})"
    return base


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

                # Build reminder text
                msg = format_reminder_message(
                    period=slot.period,
                    start_time=slot.start_time,
                    class_name=slot.class_name,
                    subject=slot.subject,
                    is_covering=is_covering,
                    covering_for_name=covering_for.name if covering_for else None,
                )

                # Send message via Telegram
                if bot_send_message_fn:
                    try:
                        await bot_send_message_fn(eff_teacher.telegram_chat_id, msg)
                    except Exception as err:
                        logger.error(f"Error dispatching Telegram message to {eff_teacher.telegram_chat_id}: {err}")
                else:
                    logger.info(f"[SIMULATED TELEGRAM SEND] To chat {eff_teacher.telegram_chat_id} ({eff_teacher.name}): {msg}")

                # Record in reminder_log
                log_entry = ReminderLog(
                    schedule_instance_id=inst.id,
                    teacher_id=eff_teacher.id,
                    sent_at=now,
                )
                session.add(log_entry)
                sent_set.add((inst.id, eff_teacher.id))
                sent_count += 1

        if sent_count > 0:
            await session.commit()
            logger.info(f"Dispatched {sent_count} period reminder(s) at {now.isoformat()}")

    return sent_count
