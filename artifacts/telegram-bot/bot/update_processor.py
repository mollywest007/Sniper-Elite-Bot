import asyncio
import time
from dataclasses import dataclass
from typing import Any, Awaitable

from telegram.ext import BaseUpdateProcessor

from .logger import logger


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
                async with entry.lock:
                    await coroutine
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
