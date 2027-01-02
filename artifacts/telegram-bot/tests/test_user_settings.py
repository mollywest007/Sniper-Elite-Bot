import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot import database
from bot.handlers.commands import cmd_set


class _AsyncContext:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, exc_type, exc, traceback):
        return None


class UserSettingsIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_database_updates_are_scoped_to_each_telegram_user(self):
        connection = SimpleNamespace(
            transaction=lambda: _AsyncContext(None),
            fetchrow=AsyncMock(
                side_effect=[
                    {"telegram_user_id": 111, "notify_buy": False},
                    {"telegram_user_id": 222, "notify_buy": False},
                ]
            ),
        )
        pool = SimpleNamespace(acquire=lambda: _AsyncContext(connection))

        with (
            patch("bot.database.pool", return_value=pool),
            patch(
                "bot.database._ensure_user_settings_row",
                new_callable=AsyncMock,
            ),
        ):
            await database.update_user_settings(111, notify_buy=False)
            await database.update_user_settings(222, notify_buy=False)

        updates = [
            query_call
            for query_call in connection.fetchrow.await_args_list
            if query_call.args[0].startswith("UPDATE bot_user_settings")
        ]
        self.assertEqual([entry.args[1] for entry in updates], [111, 222])
        self.assertTrue(
            all("WHERE telegram_user_id=$1" in entry.args[0] for entry in updates)
        )

    async def test_set_command_updates_only_the_calling_users_row(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=111, username="first_user"),
            message=message,
        )
        context = SimpleNamespace(args=["buy_amount", "0.5"])

        with (
            patch("bot.handlers.commands.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.commands.update_user_settings",
                new_callable=AsyncMock,
            ) as update_settings,
        ):
            await cmd_set(update, context)

        update_settings.assert_awaited_once_with(
            111,
            default_buy_amount_sol="0.500000000",
        )
        self.assertIn("0.5000 SOL", message.reply_text.await_args.args[0])

