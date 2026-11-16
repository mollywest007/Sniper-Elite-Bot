import asyncio
from pathlib import Path

from telegram.constants import ParseMode
from telegram.error import BadRequest, NetworkError, TelegramError

from .keyboards import kb_main
from .logger import logger
from .screens import screen_welcome
from .state import remember_active_screen


_DASHBOARD_IMAGE = Path(__file__).parent / "assets" / "dashboard.jpg"
_DASHBOARD_FILE_ID: str | None = None


async def _send_dashboard_photo(message, caption: str, markup):
    global _DASHBOARD_FILE_ID
    options = {
        "caption": caption,
        "parse_mode": ParseMode.MARKDOWN,
        "reply_markup": markup,
    }
    if _DASHBOARD_FILE_ID:
        try:
            return await message.chat.send_photo(
                photo=_DASHBOARD_FILE_ID,
                **options,
            )
        except BadRequest:
            # Telegram file IDs can expire; upload the local image once to renew it.
            _DASHBOARD_FILE_ID = None

    with _DASHBOARD_IMAGE.open("rb") as image:
        return await message.chat.send_photo(photo=image, **options)


async def send_dashboard(message, user_id: int, wallet_value: float | None = None):
    """Send the Telegram home screen as the supplied image with its menu."""
    global _DASHBOARD_FILE_ID
    text = screen_welcome(wallet_value)
    markup = kb_main(user_id)
    sent = None
    for attempt in range(3):
        try:
            sent = await _send_dashboard_photo(message, text, markup)
            photos = getattr(sent, "photo", None)
            if photos:
                _DASHBOARD_FILE_ID = photos[-1].file_id
            break
        except NetworkError as exc:
            if attempt == 2:
                logger.warning(
                    "Could not send dashboard image after retries; using text instead: %s",
                    exc,
                )
                break
            delay = 0.5 * (2 ** attempt)
            logger.warning(
                "Temporary dashboard image send failure; retrying in %.1fs: %s",
                delay,
                exc,
            )
            await asyncio.sleep(delay)
        except TelegramError as exc:
            logger.warning("Could not send dashboard image; using text instead: %s", exc)
            break

    if sent is None:
        sent = await message.chat.send_message(
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=markup,
        )
    remember_active_screen(user_id, sent)
    return sent
