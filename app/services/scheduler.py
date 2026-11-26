import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.bot.sender import send_telegram_message
from app.services.reminders import check_and_send_reminders

logger = logging.getLogger("substiq.scheduler")

scheduler = AsyncIOScheduler(timezone=settings.timezone)


async def reminder_tick_job():
    """Executed once per minute by APScheduler."""
    try:
        sent = await check_and_send_reminders(bot_send_message_fn=send_telegram_message)
        if sent > 0:
            logger.info(f"Reminder tick sent {sent} class reminder(s)")
    except Exception as e:
        logger.error(f"Error during reminder tick job: {e}", exc_info=True)


def start_scheduler():
    """Configure and start the background scheduler."""
    if not scheduler.running:
        scheduler.add_job(
            reminder_tick_job,
            trigger=IntervalTrigger(seconds=60),
            id="period_reminders_job",
            name="Check and dispatch upcoming period reminders",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )
        scheduler.start()
        logger.info(f"APScheduler started with timezone {settings.TZ}.")


def stop_scheduler():
    """Shut down the background scheduler."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("APScheduler stopped.")
