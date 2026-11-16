from pathlib import Path

from telegram.constants import ParseMode
from telegram.error import TelegramError

from .keyboards import kb_main
from .logger import logger
from .screens import screen_welcome
from .state import remember_active_screen


_DASHBOARD_IMAGE = Path(__file__).parent / "assets" / "dashboard.png"


async def send_dashboard(message, user_id: int, wallet_value: float | None = None):
    """Send the Telegram home screen as the supplied image with its menu."""
    text = screen_welcome(wallet_value)
    markup = kb_main(user_id)
    try:
        with _DASHBOARD_IMAGE.open("rb") as image:
            sent = await message.chat.send_photo(
                photo=image,
                caption=text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=markup,
            )
    except TelegramError as exc:
        logger.warning("Could not send dashboard image; using text instead: %s", exc)
        sent = await message.chat.send_message(
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=markup,
        )
    remember_active_screen(user_id, sent)
    return sent
