import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram.error import TelegramError

from bot import database
from main import backfill_telegram_usernames, record_telegram_identity


class _FakeConnection:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.executed = []
        self.fetched = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    async def execute(self, query, *args):
        self.executed.append((query, args))
        return "INSERT 0 1"

    async def fetch(self, query, *args):
        self.fetched.append((query, args))
        return self.rows


class _FakePool:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return self.connection


class TelegramUsernameTrackingTests(unittest.IsolatedAsyncioTestCase):
    async def test_activity_persists_normalized_username(self):
        connection = _FakeConnection()
        with patch("bot.database.pool", return_value=_FakePool(connection)):
            await database.touch_bot_user(1234, "@SeNpAiPl9L")

        query, args = connection.executed[0]
        self.assertIn("username = EXCLUDED.username", query)
        self.assertIn("username_checked_at = NOW()", query)
        self.assertEqual(args, (1234, "senpaipl9l"))

    async def test_username_lookup_returns_every_case_insensitive_exact_match(self):
        connection = _FakeConnection(rows=[
            {"telegram_id": 1001},
            {"telegram_id": 2002},
        ])
        with patch("bot.database.pool", return_value=_FakePool(connection)):
            matches = await database.find_user_ids_by_username("@SeNpAiPl9L")

        self.assertEqual(matches, [1001, 2002])
        query, args = connection.fetched[0]
        self.assertIn("WHERE username=$1", query)
        self.assertEqual(args, ("senpaipl9l",))

    async def test_backfill_saves_reachable_chats_and_skips_telegram_errors(self):
        bot = SimpleNamespace(
            get_chat=AsyncMock(side_effect=[
                SimpleNamespace(username="ReachableUser"),
                TelegramError("user unavailable"),
                SimpleNamespace(username=None),
            ])
        )
        with (
            patch(
                "main.get_user_ids_pending_username_backfill",
                new_callable=AsyncMock,
                return_value=[101, 202, 303],
            ),
            patch(
                "main.save_backfilled_telegram_username",
                new_callable=AsyncMock,
            ) as save,
        ):
            result = await backfill_telegram_usernames(bot)

        self.assertEqual(result, (2, 1))
        self.assertEqual(bot.get_chat.await_count, 3)
        self.assertCountEqual(
            save.await_args_list,
            [
                unittest.mock.call(101, "ReachableUser"),
                unittest.mock.call(303, None),
            ],
        )

    async def test_any_update_records_the_effective_user_identity(self):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=9876, username="SenPaIpl9L")
        )
        with patch("main.touch_bot_user", new_callable=AsyncMock) as touch:
            await record_telegram_identity(update, None)
        touch.assert_awaited_once_with(9876, "SenPaIpl9L")
