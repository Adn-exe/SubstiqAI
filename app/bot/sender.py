import logging
from telegram.constants import ParseMode

logger = logging.getLogger("substiq.bot.sender")

_running_bot = None


def escape_markdown(text: str) -> str:
    """Escape Telegram legacy Markdown control characters in dynamic text."""
    s = str(text or "")
    for ch in ("_", "*", "`", "["):
        s = s.replace(ch, f"\\{ch}")
    return s


def set_bot_instance(bot) -> None:
    global _running_bot
    _running_bot = bot


async def send_telegram_message(chat_id: int, text: str, reply_markup=None) -> bool:
    """Helper for sending outbound messages via bot, with plain-text fallback."""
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
            logger.warning(f"Markdown send failed for {chat_id} ({e}); retrying as plain text.")
            try:
                await _running_bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    reply_markup=reply_markup,
                )
                return True
            except Exception as err2:
                logger.error(f"Failed to send Telegram message to {chat_id}: {err2}")
                return False
    else:
        logger.info(f"[SIMULATED OUTBOUND TELEGRAM to {chat_id}]: {text}")
        return True
