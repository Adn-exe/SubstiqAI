import logging
from typing import Optional
from telegram.constants import ParseMode

logger = logging.getLogger("substiq.bot.sender")

_running_bot = None


def set_bot_instance(bot) -> None:
    global _running_bot
    _running_bot = bot


def get_bot_instance():
    global _running_bot
    return _running_bot


async def send_telegram_message(chat_id: int, text: str, reply_markup=None) -> bool:
    """Helper for sending outbound messages via bot."""
    global _running_bot
    if _running_bot:
        try:
            await _running_bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=reply_markup,
            )
            return True
        except Exception as e:
            logger.error(f"Failed to send Telegram message to {chat_id}: {e}")
            return False
    else:
        logger.info(f"[SIMULATED OUTBOUND TELEGRAM to {chat_id}]: {text}")
        return True
