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
_DASHBOARD_DOCUMENT_FILE_ID: str | None = None
_DASHBOARD_PHOTO_UNAVAILABLE = False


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


async def _send_dashboard_document(message, caption: str, markup):
    global _DASHBOARD_DOCUMENT_FILE_ID
    options = {
        "caption": caption,
        "parse_mode": ParseMode.MARKDOWN,
        "reply_markup": markup,
    }
    if _DASHBOARD_DOCUMENT_FILE_ID:
        try:
            return await message.chat.send_document(
                document=_DASHBOARD_DOCUMENT_FILE_ID,
                **options,
            )
        except BadRequest:
            _DASHBOARD_DOCUMENT_FILE_ID = None

    with _DASHBOARD_IMAGE.open("rb") as image:
        return await message.chat.send_document(document=image, **options)


async def send_dashboard(message, user_id: int, wallet_value: float | None = None):
    """Send the Telegram home screen as the supplied image with its menu."""
    global _DASHBOARD_FILE_ID
    global _DASHBOARD_PHOTO_UNAVAILABLE
    text = screen_welcome(wallet_value)
    markup = kb_main(user_id)
    sent = None
    if not _DASHBOARD_PHOTO_UNAVAILABLE:
        for attempt in range(2):
            try:
                sent = await _send_dashboard_photo(message, text, markup)
                photos = getattr(sent, "photo", None)
                if photos:
                    _DASHBOARD_FILE_ID = photos[-1].file_id
                break
            except NetworkError as exc:
                if attempt == 0:
                    logger.warning(
                        "Temporary dashboard photo error; retrying once: %s",
                        exc,
                    )
                    await asyncio.sleep(0.25)
                else:
                    logger.warning(
                        "Telegram rejected dashboard photo twice; switching to document: %s",
                        exc,
                    )
                    _DASHBOARD_PHOTO_UNAVAILABLE = True
            except TelegramError as exc:
                logger.warning(
                    "Could not send dashboard photo; switching to document: %s",
                    exc,
                )
                _DASHBOARD_PHOTO_UNAVAILABLE = True
                break

    if sent is None:
        try:
            sent = await _send_dashboard_document(message, text, markup)
            document = getattr(sent, "document", None)
            if document:
                _DASHBOARD_DOCUMENT_FILE_ID = document.file_id
        except TelegramError as exc:
            logger.warning(
                "Could not send dashboard as photo or document; using text: %s",
                exc,
            )
            sent = await message.chat.send_message(
                text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=markup,
            )
    remember_active_screen(user_id, sent)
    return sent
