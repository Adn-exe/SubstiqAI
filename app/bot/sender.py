import asyncio
import logging
from sqlalchemy import select
from app.db.models import Teacher
from app.db.session import async_session
from telegram.constants import ParseMode
from telegram.error import TelegramError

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


async def send_disconnect_notice(chat_id: int) -> bool:
    if _running_bot is None:
        return False
    try:
        # The disconnect transaction holds a SQLite write lock until this attempt finishes.
        async with asyncio.timeout(3):
            await _running_bot.send_message(
                chat_id=chat_id,
                text=(
                    "Your coordinator has disconnected this Telegram account from SubstiqAI. "
                    "It is no longer linked to your teacher profile and will no longer receive "
                    "class reminders or substitution requests. To link a new account, "
                    "please contact your coordinator for a fresh registration link."
                ),
            )
        return True
    except (TelegramError, TimeoutError) as exc:
        logger.warning("Could not confirm delivery of the Telegram disconnect notice: %s", exc)
        return False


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


async def current_chat_id(teacher_id: int) -> int | None:
    async with async_session() as session:
        return await session.scalar(select(Teacher.telegram_chat_id).where(Teacher.id == teacher_id))


async def send_teacher_message(teacher_id: int, text: str, reply_markup=None) -> bool:
    chat_id = await current_chat_id(teacher_id)
    if chat_id is None:
        return False
    return await send_telegram_message(chat_id, text, reply_markup)
