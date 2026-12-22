import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot.handlers.admin import cmd_smartsl_stats


class SmartStopLossAdminTests(unittest.IsolatedAsyncioTestCase):
    async def test_stats_command_ignores_non_owner(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message)
        with (
            patch("bot.handlers.admin._owner_private_update", return_value=False),
            patch(
                "bot.handlers.admin.get_smart_sl_stats",
                new_callable=AsyncMock,
            ) as get_stats,
        ):
            await cmd_smartsl_stats(update, SimpleNamespace())

        get_stats.assert_not_awaited()
        message.reply_text.assert_not_awaited()

    async def test_owner_stats_show_recoveries_and_further_drops(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message)
        with (
            patch("bot.handlers.admin._owner_private_update", return_value=True),
            patch(
                "bot.handlers.admin.get_smart_sl_stats",
                new_callable=AsyncMock,
                return_value={
                    "stopouts": 4,
                    "recoveries": 2,
                    "further_drops": 3,
                    "waiting": 1,
                },
            ),
        ):
            await cmd_smartsl_stats(update, SimpleNamespace())

        text = message.reply_text.await_args.args[0]
        self.assertIn("Re-entry-armed stop-outs: 4", text)
        self.assertIn("Confirmed recoveries: 2", text)
        self.assertIn("Further drops (10% below stop-out): 3", text)
        self.assertIn("Currently waiting for recovery: 1", text)
