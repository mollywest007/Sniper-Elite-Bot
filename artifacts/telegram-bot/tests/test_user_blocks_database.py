import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot import database
from bot.update_processor import PerUserUpdateProcessor


class FakeBlockDatabase:
    def __init__(self):
        self.blocks = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    def acquire(self):
        return self

    async def fetchval(self, query, *args):
        if "INSERT INTO telegram_user_blocks" in query:
            user_id, username, reason, monitor = args
            if user_id in self.blocks:
                return None
            self.blocks[user_id] = {
                "username": username,
                "reason": reason,
                "monitor": monitor,
            }
            return user_id
        if "SELECT EXISTS" in query and "telegram_user_blocks" in query:
            return args[0] in self.blocks
        if "DELETE FROM telegram_user_blocks" in query:
            return self.blocks.pop(args[0], None) is not None and args[0]
        raise AssertionError(f"Unexpected database statement: {query}")


class UserBlocksDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_block_is_stored_separately_and_survives_new_processor_instances(self):
        fake_db = FakeBlockDatabase()
        user_id = 918273
        with patch("bot.database.pool", return_value=fake_db):
            inserted = await database.create_user_block(
                user_id,
                "sample_user",
                "abuse",
                True,
            )
            self.assertTrue(inserted)

            for _ in range(2):
                message = SimpleNamespace(reply_text=AsyncMock())
                update = SimpleNamespace(
                    effective_user=SimpleNamespace(id=user_id, username="renamed_user"),
                    callback_query=None,
                    effective_message=message,
                )
                handler_action = asyncio.get_running_loop().create_future()
                handler_action.set_result(None)
                processor = PerUserUpdateProcessor()
                await processor.process_update(update, handler_action)
                message.reply_text.assert_awaited_once_with("You can't use this bot.")
                await processor.shutdown()

        self.assertEqual(
            fake_db.blocks[user_id],
            {"username": "sample_user", "reason": "abuse", "monitor": True},
        )

    async def test_duplicate_block_does_not_overwrite_existing_choice_or_reason(self):
        fake_db = FakeBlockDatabase()
        with patch("bot.database.pool", return_value=fake_db):
            first = await database.create_user_block(345, "first_name", "first reason", True)
            second = await database.create_user_block(345, "changed_name", "new reason", False)

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(
            fake_db.blocks[345],
            {"username": "first_name", "reason": "first reason", "monitor": True},
        )

    async def test_unblock_removes_only_the_block_record(self):
        fake_db = FakeBlockDatabase()
        fake_db.blocks = {
            101: {"username": "user_a", "reason": None, "monitor": True},
            202: {"username": "user_b", "reason": "reason", "monitor": False},
        }
        with patch("bot.database.pool", return_value=fake_db):
            removed = await database.remove_user_block(101)

        self.assertTrue(removed)
        self.assertEqual(set(fake_db.blocks), {202})

    async def test_unblocked_user_reaches_handler_again(self):
        fake_db = FakeBlockDatabase()
        fake_db.blocks[101] = {
            "username": "user_a",
            "reason": None,
            "monitor": True,
        }
        with patch("bot.database.pool", return_value=fake_db):
            await database.remove_user_block(101)
            reached_handler = False

            async def handler_action():
                nonlocal reached_handler
                reached_handler = True

            processor = PerUserUpdateProcessor()
            await processor.process_update(
                SimpleNamespace(
                    effective_user=SimpleNamespace(id=101, username="user_a"),
                    callback_query=None,
                ),
                handler_action(),
            )
            await processor.shutdown()

        self.assertTrue(reached_handler)

    async def test_leave_trades_alone_filter_only_uses_block_table(self):
        connection = SimpleNamespace(fetch=AsyncMock(return_value=[]))
        pool = SimpleNamespace(acquire=lambda: _AcquireContext(connection))
        with patch("bot.database.pool", return_value=pool):
            await database.get_positions()
        sql = connection.fetch.await_args.args[0]
        self.assertIn("FROM positions p", sql)
        self.assertIn("FROM telegram_user_blocks b", sql)
        self.assertIn("b.monitor_open_trades=FALSE", sql)
        self.assertNotIn("DELETE", sql.upper())


class _AcquireContext:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, exc_type, exc, traceback):
        return None
