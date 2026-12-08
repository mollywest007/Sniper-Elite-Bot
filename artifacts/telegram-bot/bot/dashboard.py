import asyncio
import time
from pathlib import Path

from telegram import InputFile, InputMediaPhoto
from telegram.constants import ParseMode
from telegram.error import BadRequest, NetworkError, TelegramError

from .keyboards import kb_main
from .logger import logger
from .screens import screen_welcome
from .state import remember_active_screen


_DASHBOARD_IMAGE = Path(__file__).parent / "assets" / "dashboard.jpg"
_DASHBOARD_FILE_ID: str | None = None
_DASHBOARD_DOCUMENT_FILE_ID: str | None = None
_DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = 0.0
_DASHBOARD_MEDIA_COOLDOWN_SECONDS = 5.0
_DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS = 10.0
_DASHBOARD_MEDIA_RETRY_DELAY_SECONDS = 0.35
_DASHBOARD_MEDIA_ATTEMPTS = 2


def cache_dashboard_file_id(message) -> None:
    """Keep Telegram's reusable photo ID before navigation replaces the home screen."""
    global _DASHBOARD_FILE_ID
    caption = (getattr(message, "caption", None) or "").lstrip("*")
    photos = getattr(message, "photo", None)
    if caption.startswith("Main Menu") and photos:
        _DASHBOARD_FILE_ID = photos[-1].file_id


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
                read_timeout=_DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS,
                **options,
            )
        except BadRequest:
            # Telegram file IDs can expire; upload the local image once to renew it.
            _DASHBOARD_FILE_ID = None

    with _DASHBOARD_IMAGE.open("rb") as image:
        photo = InputFile(image, filename="phase-snipe-dashboard.jpg")
    return await message.chat.send_photo(
        photo=photo,
        read_timeout=_DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS,
        **options,
    )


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
                read_timeout=_DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS,
                **options,
            )
        except BadRequest:
            _DASHBOARD_DOCUMENT_FILE_ID = None

    with _DASHBOARD_IMAGE.open("rb") as image:
        document = InputFile(image, filename="phase-snipe-dashboard.jpg")
    return await message.chat.send_document(
        document=document,
        read_timeout=_DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS,
        **options,
    )


async def _send_dashboard_photo_with_retry(message, caption: str, markup):
    for attempt in range(1, _DASHBOARD_MEDIA_ATTEMPTS + 1):
        try:
            return await _send_dashboard_photo(message, caption, markup)
        except BadRequest:
            raise
        except NetworkError:
            if attempt == _DASHBOARD_MEDIA_ATTEMPTS:
                raise
            logger.warning(
                "Dashboard image upload failed; retrying once before text fallback"
            )
            await asyncio.sleep(_DASHBOARD_MEDIA_RETRY_DELAY_SECONDS)


async def _send_text_dashboard(message, text: str, markup, edit_existing: bool):
    if edit_existing:
        try:
            if getattr(message, "photo", None):
                return await message.edit_caption(
                    caption=text,
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=markup,
                )
            return await message.edit_text(
                text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=markup,
            )
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return message
            logger.debug("Could not update existing dashboard text: %s", exc)
        except TelegramError as exc:
            logger.debug("Could not update existing dashboard text: %s", exc)
    return await message.chat.send_message(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=markup,
    )


async def send_dashboard(
    message,
    user_id: int,
    wallet_value: float | None = None,
    *,
    edit_existing: bool = False,
    force_media: bool = False,
):
    """Send the Telegram home screen as the supplied image with its menu."""
    global _DASHBOARD_FILE_ID
    global _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL
    text = screen_welcome(wallet_value)
    markup = kb_main(user_id)
    sent = None

    # Recover the cache before either editing this dashboard or replacing it
    # with another screen, so returning home never needs a fresh upload.
    cache_dashboard_file_id(message)

    # Explicit /start, /menu, and Home actions should retry the banner even
    # if a previous transient Telegram media outage put uploads in cooldown.
    if force_media:
        _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = 0.0

    if (
        edit_existing
        and getattr(message, "photo", None)
        and _DASHBOARD_FILE_ID
        and time.monotonic() >= _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL
    ):
        try:
            for attempt in range(1, _DASHBOARD_MEDIA_ATTEMPTS + 1):
                try:
                    sent = await message.edit_media(
                        media=InputMediaPhoto(
                            media=_DASHBOARD_FILE_ID,
                            caption=text,
                            parse_mode=ParseMode.MARKDOWN,
                        ),
                        reply_markup=markup,
                        read_timeout=_DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS,
                    )
                    break
                except NetworkError:
                    if attempt == _DASHBOARD_MEDIA_ATTEMPTS:
                        raise
                    logger.warning(
                        "Dashboard image refresh failed; retrying once"
                    )
                    await asyncio.sleep(_DASHBOARD_MEDIA_RETRY_DELAY_SECONDS)
            if isinstance(sent, bool):
                sent = message
            remember_active_screen(user_id, sent)
            return sent
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                remember_active_screen(user_id, message)
                return message
            _DASHBOARD_FILE_ID = None
            logger.debug("Could not update the dashboard photo in place: %s", exc)
        except NetworkError as exc:
            _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = (
                time.monotonic() + _DASHBOARD_MEDIA_COOLDOWN_SECONDS
            )
            logger.warning(
                "Telegram media API failed while refreshing dashboard; using text menu: %s",
                exc,
            )
            sent = await _send_text_dashboard(message, text, markup, edit_existing)
            remember_active_screen(user_id, sent)
            return sent
        except TelegramError as exc:
            logger.warning("Could not update dashboard photo in place: %s", exc)

    if time.monotonic() >= _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL:
        try:
            sent = await _send_dashboard_photo_with_retry(message, text, markup)
            photos = getattr(sent, "photo", None)
            if photos:
                _DASHBOARD_FILE_ID = photos[-1].file_id
            _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = 0.0
        except BadRequest as exc:
            logger.warning("Telegram rejected the dashboard photo; trying it as a document: %s", exc)
            try:
                sent = await _send_dashboard_document(message, text, markup)
                document = getattr(sent, "document", None)
                if document:
                    _DASHBOARD_DOCUMENT_FILE_ID = document.file_id
            except NetworkError as document_error:
                _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = (
                    time.monotonic() + _DASHBOARD_MEDIA_COOLDOWN_SECONDS
                )
                logger.warning(
                    "Telegram media API failed for the document too; using text menu: %s",
                    document_error,
                )
            except TelegramError as document_error:
                logger.warning(
                    "Could not send dashboard as a document; using text menu: %s",
                    document_error,
                )
        except NetworkError as exc:
            _DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = (
                time.monotonic() + _DASHBOARD_MEDIA_COOLDOWN_SECONDS
            )
            logger.warning(
                "Telegram media API failed; using text menu and pausing media retries for %.0fs: %s",
                _DASHBOARD_MEDIA_COOLDOWN_SECONDS,
                exc,
            )
        except TelegramError as exc:
            logger.warning("Could not send dashboard image; using text menu: %s", exc)
    else:
        logger.info("Telegram media is in cooldown; sending the text menu without another upload")

    if sent is None:
        sent = await _send_text_dashboard(message, text, markup, edit_existing)
    remember_active_screen(user_id, sent)
    return sent
