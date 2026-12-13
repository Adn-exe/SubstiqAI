import logging
from typing import Optional
from telegram import BotCommand
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from app.config import settings
from app.bot.sender import set_bot_instance
from app.bot.handlers import (
    cancel_command,
    free_command,
    help_command,
    mycovers_command,
    mystatus_command,
    nextclass_command,
    start_command,
    recovery_command,
    today_command,
    tomorrow_command,
)
from app.bot.callbacks import handle_agent_free_text_request, handle_callback_query

logger = logging.getLogger("substiq.bot.engine")

# Global reference to running bot Application
bot_app: Optional[Application] = None


def create_bot_application() -> Optional[Application]:
    if not settings.TELEGRAM_BOT_TOKEN:
        logger.warning("TELEGRAM_BOT_TOKEN is not set. Bot will run in mock/local simulation mode.")
        return None

    app = (
        ApplicationBuilder()
        .token(settings.TELEGRAM_BOT_TOKEN)
        .connect_timeout(15.0)
        .read_timeout(15.0)
        .write_timeout(15.0)
        .pool_timeout(10.0)
        .build()
    )

    app.add_handler(CommandHandler("recovery", recovery_command))
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("nextclass", nextclass_command))
    app.add_handler(CommandHandler("today", today_command))
    app.add_handler(CommandHandler("tomorrow", tomorrow_command))
    app.add_handler(CommandHandler("free", free_command))
    app.add_handler(CommandHandler("mycovers", mycovers_command))
    app.add_handler(CommandHandler("mystatus", mystatus_command))
    app.add_handler(CommandHandler("cancel", cancel_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(handle_callback_query))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_agent_free_text_request))

    return app


async def start_bot_background() -> None:
    """Starts the Telegram bot polling inside the running asyncio loop."""
    global bot_app
    bot_app = create_bot_application()
    if not bot_app:
        return

    logger.info("Initializing and starting Telegram bot in polling mode...")
    try:
<<<<<<< Updated upstream
        await bot_app.bot.set_my_commands([
            BotCommand("nextclass", "Your next upcoming class & countdown"),
            BotCommand("today", "Today's full timetable"),
            BotCommand("tomorrow", "Tomorrow's full timetable"),
            BotCommand("free", "Your free periods today"),
            BotCommand("mycovers", "Upcoming confirmed substitutions"),
            BotCommand("mystatus", "Recent request statuses"),
            BotCommand("cancel", "Cancel an active request"),
            BotCommand("recovery", "Get a password to change Telegram accounts"),
            BotCommand("help", "Show all commands & examples"),
            BotCommand("start", "Connect or view quick commands"),
        ])
=======
        await bot_app.initialize()
        set_bot_instance(bot_app.bot)
        try:
            await bot_app.bot.set_my_commands([
                BotCommand("nextclass", "Your next upcoming class & countdown"),
                BotCommand("today", "Today's full timetable"),
                BotCommand("tomorrow", "Tomorrow's full timetable"),
                BotCommand("free", "Your free periods today"),
                BotCommand("mycovers", "Upcoming confirmed substitutions"),
                BotCommand("mystatus", "Recent request statuses"),
                BotCommand("cancel", "Cancel an active request"),
                BotCommand("help", "Show all commands & examples"),
                BotCommand("start", "Connect or view quick commands"),
            ])
        except Exception as e:
            logger.warning(f"Could not set Telegram bot commands menu: {e}")
        await bot_app.start()
        await bot_app.updater.start_polling(drop_pending_updates=False)
        logger.info("Telegram bot polling started successfully.")
>>>>>>> Stashed changes
    except Exception as e:
        logger.error(f"Telegram bot startup failed ({e}). Continuing in web/demo mode without live polling.")
        bot_app = None


async def stop_bot_background() -> None:
    """Gracefully shuts down the Telegram bot."""
    global bot_app
    if bot_app:
        logger.info("Stopping Telegram bot...")
        if bot_app.updater and bot_app.updater.running:
            await bot_app.updater.stop()
        if bot_app.running:
            await bot_app.stop()
        await bot_app.shutdown()
        logger.info("Telegram bot shut down cleanly.")
