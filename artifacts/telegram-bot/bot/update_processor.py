import asyncio
import time
from dataclasses import dataclass
from typing import Any, Awaitable

from telegram.error import TelegramError
from telegram.ext import BaseUpdateProcessor

from .config import BLOCKED_TELEGRAM_USERNAMES
from .database import is_user_blocked
from .logger import logger
from .state import invalidate_token_lookup


_ACKNOWLEDGED_CALLBACK_IDS: set[str] = set()
_MAX_ACKNOWLEDGED_CALLBACK_IDS = 4096
_BLOCKED_USER_MESSAGE = "You can't use this bot."


def consume_callback_ack(callback_id: str) -> bool:
    """Return whether the processor already acknowledged this callback."""
    if callback_id not in _ACKNOWLEDGED_CALLBACK_IDS:
        return False
    _ACKNOWLEDGED_CALLBACK_IDS.discard(callback_id)
    return True


async def _answer_callback(query, callback_id: str) -> None:
    """Acknowledge taps without putting the screen update behind network RTT."""
    message = {
        "menu:home": "Opening dashboard…",
        "menu:refresh": "Refreshing dashboard…",
        "wallet:panel": "Opening wallet…",
        "wallet:refresh": "Refreshing wallet…",
        "withdraw:start": "Opening withdrawal…",
    }.get(getattr(query, "data", None))
    try:
        options = {
            "connect_timeout": 0.4,
            "read_timeout": 0.5,
            "write_timeout": 0.5,
            "pool_timeout": 0.25,
        }
        if message:
            options["text"] = message
        await query.answer(**options)
    except TelegramError as exc:
        logger.warning(
            "Telegram callback acknowledgement failed in background "
            "(callback=%s): %s",
            callback_id,
            exc,
        )
    except Exception:
        logger.exception(
            "Unexpected callback acknowledgement failure (callback=%s)",
            callback_id,
        )


async def _reject_blocked_update(update: object) -> bool:
    """Refuse blocked users before cache, callback, identity, or handler logic."""
    user = getattr(update, "effective_user", None)
    user_id = getattr(user, "id", None)
    if not isinstance(user_id, int):
        return False

    username = (getattr(user, "username", None) or "").lstrip("@").casefold()
    try:
        blocked = username in BLOCKED_TELEGRAM_USERNAMES or await is_user_blocked(user_id)
    except Exception:
        # Fail closed: a missing/unavailable block table must not let a blocked
        # account reach any command or callback while still surfacing the fault.
        logger.exception("Could not verify Telegram access block; update was denied")
        return True
    if not blocked:
        return False

    query = getattr(update, "callback_query", None)
    try:
        if query:
            await query.answer(_BLOCKED_USER_MESSAGE, show_alert=True)
        else:
            message = getattr(update, "effective_message", None)
            if message:
                await message.reply_text(_BLOCKED_USER_MESSAGE)
    except TelegramError:
        # A Telegram delivery failure still must not let the handler run.
        pass
    return True


@dataclass
class _UserLock:
    lock: asyncio.Lock
    active_updates: int = 0


class PerUserUpdateProcessor(BaseUpdateProcessor):
    """Process different users concurrently while preserving each user's order."""

    def __init__(self, max_concurrent_updates: int = 16):
        super().__init__(max_concurrent_updates)
        self._user_locks: dict[int, _UserLock] = {}

    async def initialize(self) -> None:
        return None

    async def shutdown(self) -> None:
        self._user_locks.clear()

    async def do_process_update(
        self,
        update: object,
        coroutine: Awaitable[Any],
    ) -> None:
        started = time.monotonic()
        user = getattr(update, "effective_user", None)
        user_id = getattr(user, "id", None)
        query = getattr(update, "callback_query", None)
        username = (getattr(user, "username", None) or "").lstrip("@").casefold()
        if await _reject_blocked_update(update):
            return
        if isinstance(user_id, int):
            # A newer message/button tap means any older token lookup should
            # not be allowed to overwrite the screen the user is navigating to.
            invalidate_token_lookup(user_id)
        if query and username not in BLOCKED_TELEGRAM_USERNAMES:
            callback_id = getattr(query, "id", None)
            if callback_id:
                _ACKNOWLEDGED_CALLBACK_IDS.add(callback_id)
                if len(_ACKNOWLEDGED_CALLBACK_IDS) > _MAX_ACKNOWLEDGED_CALLBACK_IDS:
                    _ACKNOWLEDGED_CALLBACK_IDS.pop()
                # Run the answer request concurrently with the handler. The
                # user gets the screen update as soon as its DB/API work ends,
                # instead of waiting for two sequential Telegram round trips.
                asyncio.create_task(_answer_callback(query, callback_id))

        try:
            if not isinstance(user_id, int):
                await coroutine
                return

            entry = self._user_locks.get(user_id)
            if entry is None:
                entry = _UserLock(lock=asyncio.Lock())
                self._user_locks[user_id] = entry
            entry.active_updates += 1
            try:
                queued_at = time.monotonic()
                async with entry.lock:
                    queue_wait = time.monotonic() - queued_at
                    if queue_wait >= 0.25:
                        logger.warning(
                            "Telegram update waited %.2fs for the user's previous action "
                            "(type=%s, user=%s)",
                            queue_wait,
                            type(update).__name__,
                            user_id,
                        )
                    action_started = time.monotonic()
                    await coroutine
                    action_elapsed = time.monotonic() - action_started
                    if action_elapsed >= 0.5:
                        logger.info(
                            "Telegram action completed in %.2fs (type=%s, user=%s)",
                            action_elapsed,
                            type(update).__name__,
                            user_id,
                        )
            finally:
                entry.active_updates -= 1
                if entry.active_updates == 0:
                    self._user_locks.pop(user_id, None)
        finally:
            elapsed = time.monotonic() - started
            if elapsed >= 0.8:
                logger.warning(
                    "Telegram update took %.2fs (type=%s, user=%s)",
                    elapsed,
                    type(update).__name__,
                    user_id if isinstance(user_id, int) else "unknown",
                )
