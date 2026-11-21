import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from telegram.ext import ApplicationHandlerStop

from main import reject_blocked_user


class BlockedUserTests(unittest.IsolatedAsyncioTestCase):
    async def test_blocked_username_is_stopped_before_handlers(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=987654, username="TbZz123457"),
            callback_query=None,
            effective_message=message,
        )

        with self.assertRaises(ApplicationHandlerStop):
            await reject_blocked_user(update, SimpleNamespace())

        message.reply_text.assert_awaited_once_with(
            "You don't have access to this bot."
        )

    async def test_blocked_callback_gets_alert_and_is_stopped(self):
        query = SimpleNamespace(answer=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=987654, username="tbzz123457"),
            callback_query=query,
            effective_message=None,
        )

        with self.assertRaises(ApplicationHandlerStop):
            await reject_blocked_user(update, SimpleNamespace())

        query.answer.assert_awaited_once_with(
            "You don't have access to this bot.",
            show_alert=True,
        )

    async def test_other_users_continue_to_normal_handlers(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123, username="another_user"),
            callback_query=None,
            effective_message=message,
        )

        self.assertIsNone(await reject_blocked_user(update, SimpleNamespace()))
        message.reply_text.assert_not_awaited()
