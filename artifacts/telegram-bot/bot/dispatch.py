import asyncio
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Any

from telegram.error import BadRequest

from .logger import logger

_user_locks: dict[int, asyncio.Lock] = {}


def serialize_user_updates(
    handler: Callable[..., Awaitable[Any]],
    *,
    acknowledge_callback: bool = False,
) -> Callable[..., Awaitable[Any]]:
    """Run separate users concurrently while preserving each user's update order."""

    async def wrapped(update, context):
        user = update.effective_user
        query = getattr(update, "callback_query", None) if acknowledge_callback else None

        # Stop Telegram's button spinner immediately, even if this user has an
        # earlier slow action queued ahead of the current one.
        if query:
            try:
                await query.answer()
            except BadRequest as exc:
                error = str(exc).lower()
                if "query is too old" in error or "query id is invalid" in error:
                    logger.info(
                        "Ignoring expired Telegram callback: user=%s data=%s",
                        getattr(user, "id", "unknown"),
                        query.data or "<empty>",
                    )
                    return
                raise
            context._phase_snipe_callback_acknowledged = True

        if not user:
            return await handler(update, context)

        lock = _user_locks.get(user.id)
        if lock is None:
            lock = _user_locks[user.id] = asyncio.Lock()

        started = perf_counter()
        try:
            async with lock:
                return await handler(update, context)
        finally:
            if query:
                context._phase_snipe_callback_acknowledged = False
            elapsed = perf_counter() - started
            if elapsed >= 1:
                logger.info(
                    "Telegram %s processing took %.2fs for user %s",
                    "callback" if query else "update",
                    elapsed,
                    user.id,
                )

    return wrapped
