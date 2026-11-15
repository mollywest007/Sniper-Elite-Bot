import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot.handlers.callbacks import handle_callback
from bot.keyboards import kb_main
from bot.screens import screen_welcome
from bot.state import wallet_generated


class MainMenuTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.user_id = 751204
        self.was_ready = self.user_id in wallet_generated
        wallet_generated.discard(self.user_id)

    def tearDown(self):
        wallet_generated.discard(self.user_id)
        if self.was_ready:
            wallet_generated.add(self.user_id)

    def test_main_menu_matches_requested_six_row_layout(self):
        rows = kb_main(self.user_id).inline_keyboard
        self.assertEqual(
            [[button.text for button in row] for row in rows],
            [
                ["Buy", "Sell"],
                ["Positions", "Limit Orders", "DCA Orders"],
                ["Copy Trade", "Sniper"],
                ["Tranches", "Rewards", "Watchlist"],
                ["Withdraw", "Import Wallet", "Settings"],
                ["Help", "Refresh"],
            ],
        )

    def test_buttons_have_routes_for_supported_and_unavailable_features(self):
        rows = kb_main(self.user_id).inline_keyboard
        callbacks = {
            button.text: button.callback_data
            for row in rows
            for button in row
        }
        self.assertEqual(callbacks["Buy"], "sniper:paste_ca")
        self.assertEqual(callbacks["Sell"], "sell:menu")
        self.assertEqual(callbacks["Positions"], "portfolio")
        self.assertEqual(callbacks["DCA Orders"], "feature:unavailable:dca")
        self.assertEqual(callbacks["Watchlist"], "feature:unavailable:watchlist")
        self.assertEqual(callbacks["Withdraw"], "withdraw:start")
        self.assertEqual(callbacks["Import Wallet"], "wallet:show")

    def test_dashboard_is_lively_but_discloses_internal_only_trading(self):
        dashboard = screen_welcome(1.25)
        self.assertIn("⚡ *Phase Snipe*", dashboard)
        self.assertIn("🔎 *Live token insights*", dashboard)
        self.assertIn("🎛️ *Strategy controls*", dashboard)
        self.assertIn("💼 *Wallet tools*", dashboard)
        self.assertIn("🔔 *Wallet alerts*", dashboard)
        self.assertIn("do not submit token swaps on-chain", dashboard)
        self.assertIn("P/L is an estimate", dashboard)

    def test_dashboard_explains_wallet_setup_without_inviting_key_sharing(self):
        dashboard = screen_welcome(None)
        self.assertIn("Setup needed", dashboard)
        self.assertIn("External wallet imports aren't supported", dashboard)
        self.assertIn("never send a private key", dashboard)

    async def test_sell_entry_discloses_internal_only_close(self):
        message = SimpleNamespace()
        query = SimpleNamespace(
            data="sell:menu",
            answer=AsyncMock(),
            message=message,
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )
        with (
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch("bot.handlers.callbacks._edit", new_callable=AsyncMock) as edit,
        ):
            await handle_callback(update, None)
            await asyncio.sleep(0)

        text = edit.await_args.args[1]
        self.assertIn("does not submit an on-chain sell transaction", text)
        self.assertEqual(
            edit.await_args.args[2].inline_keyboard[0][0].callback_data,
            "portfolio",
        )

    async def test_unavailable_feature_button_says_not_available(self):
        query = SimpleNamespace(
            data="feature:unavailable:dca",
            answer=AsyncMock(),
            message=SimpleNamespace(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )
        with (
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch("bot.handlers.callbacks._edit", new_callable=AsyncMock) as edit,
        ):
            await handle_callback(update, None)

        self.assertIn("DCA Orders", edit.await_args.args[1])
        self.assertIn("isn't available", edit.await_args.args[1])
