import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from main import (
    BOT_PROFILE_DESCRIPTION,
    BOT_SHORT_DESCRIPTION,
    post_init,
)


class TelegramProfileDescriptionTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_sets_the_requested_description_fields(self):
        bot = SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(username="phase_snipe", id=123)),
            delete_webhook=AsyncMock(return_value=True),
            set_my_short_description=AsyncMock(return_value=True),
            set_my_description=AsyncMock(return_value=True),
            set_my_commands=AsyncMock(return_value=True),
        )
        app = SimpleNamespace(bot=bot, bot_data={})

        with (
            patch(
                "main.start_readiness_server",
                new_callable=AsyncMock,
            ) as start_readiness_server,
            patch("main.init_pool", new_callable=AsyncMock),
            patch("main.seed", new_callable=AsyncMock),
            patch(
                "main.load_wallet_generated_users",
                new_callable=AsyncMock,
                return_value=set(),
            ),
        ):
            await post_init(app)
            await app.bot_data["metadata_sync_task"]

        start_readiness_server.assert_awaited_once_with()
        bot.get_me.assert_awaited_once_with()
        bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False)
        bot.set_my_short_description.assert_awaited_once_with(
            "Best way to trade on Solana. Copy trade any wallet & trade faster + easier "
            "than anyone else!"
        )
        bot.set_my_description.assert_awaited_once_with(
            "The best onchain tools. Your edge in\n"
            "the arena. Buy, sell and snipe instantly. Exclusive realtime data and\n"
            "automation"
        )
        self.assertEqual(
            BOT_SHORT_DESCRIPTION,
            "Best way to trade on Solana. Copy trade any wallet & trade faster + easier "
            "than anyone else!",
        )
        self.assertEqual(
            BOT_PROFILE_DESCRIPTION,
            "The best onchain tools. Your edge in\n"
            "the arena. Buy, sell and snipe instantly. Exclusive realtime data and\n"
            "automation",
        )
