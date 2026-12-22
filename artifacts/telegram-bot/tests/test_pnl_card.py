from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from PIL import Image

from bot.handlers.monitors import monitor_positions
from bot.pnl_card import build_pnl_caption, render_pnl_card


class PnlCardTests(TestCase):
    def test_card_renders_as_png_and_displays_a_dollar_amount(self):
        card = render_pnl_card(1.25, 160.0)

        self.assertEqual(card.name, "pnl-card.png")
        with Image.open(card) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (1536, 1024))

    def test_loss_renders_and_caption_shows_actual_sol_and_rate_estimate(self):
        caption = build_pnl_caption(
            "🛑 Stop Loss Reached",
            "TEST",
            -0.25,
            -12.5,
            160.0,
            note="No on-chain sell transaction was sent.",
        )

        self.assertIn("-0.2500 SOL (-12.50%)", caption)
        self.assertIn("-$40.00", caption)
        self.assertIn("current rate", caption)
        self.assertIn("No on-chain sell transaction was sent", caption)

    def test_missing_sol_rate_is_reported_instead_of_fabricating_usd(self):
        caption = build_pnl_caption(
            "✅ Position Closed",
            "TEST",
            0.1,
            5.0,
            None,
        )

        self.assertIn("USD estimate: `unavailable`", caption)


class AutomaticClosePnlCardTests(IsolatedAsyncioTestCase):
    async def test_take_profit_notification_sends_the_card_and_real_result(self):
        position = {
            "id": 42,
            "telegram_user_id": 1234,
            "contract_address": "11111111111111111111111111111111",
        }
        settled = {
            "reason": "take_profit",
            "symbol": "TEST",
            "pnl_sol": 0.5,
            "pnl_percent": 25.0,
            "current_price_sol": 0.012,
            "value_sol": 2.5,
            "balance_sol": 5.5,
        }
        bot = SimpleNamespace(send_photo=AsyncMock())
        with (
            patch(
                "bot.database.get_positions",
                new_callable=AsyncMock,
                return_value=[position],
            ),
            patch(
                "bot.database.get_smart_sl_settings_map",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "bot.database.get_smart_sl_waiting_runs",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "bot.database.expire_smart_sl_runs",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "bot.database.settle_position_if_triggered",
                new_callable=AsyncMock,
                return_value=settled,
            ),
            patch(
                "bot.database.is_user_blocked",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "bot.market.fetch_token_market",
                new_callable=AsyncMock,
                return_value={"price_sol": 0.012},
            ),
            patch(
                "bot.handlers.monitors.fetch_sol_usd_price",
                new_callable=AsyncMock,
                return_value=160.0,
            ),
        ):
            await monitor_positions(SimpleNamespace(bot=bot))

        sent = bot.send_photo.await_args.kwargs
        self.assertEqual(sent["chat_id"], 1234)
        self.assertIn("Take Profit Reached", sent["caption"])
        self.assertIn("+0.5000 SOL (+25.00%)", sent["caption"])
        self.assertIn("+$80.00", sent["caption"])
        self.assertNotIn("portfolio position was closed internally", sent["caption"])
        self.assertEqual(sent["photo"].read(8), b"\x89PNG\r\n\x1a\n")
