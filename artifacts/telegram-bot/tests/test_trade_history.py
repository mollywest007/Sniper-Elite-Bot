import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from bot.handlers.callbacks import handle_callback
from bot.screens import screen_trade_history


USER_ID = 864209


def make_closed_trade(symbol, pnl_sol, pnl_percent, executed_at):
    return {
        "token_symbol": symbol,
        "contract_address": "11111111111111111111111111111111",
        "price_sol": 0.012,
        "pnl_sol": pnl_sol,
        "pnl_percent": pnl_percent,
        "executed_at": executed_at,
    }


class TradeHistoryScreenTests(TestCase):
    def test_displays_realized_wins_losses_and_net_pnl(self):
        text = screen_trade_history(
            [
                make_closed_trade("WINNER", 0.2, 20.0, datetime(2026, 11, 3, 12, 30)),
                make_closed_trade("LOSER", -0.1, -10.0, datetime(2026, 11, 3, 11, 15)),
            ]
        )

        self.assertIn("My Trade History — Wins & Losses", text)
        self.assertIn("`1` wins", text)
        self.assertIn("`1` losses", text)
        self.assertIn("`+0.2000 SOL`", text)
        self.assertIn("`-0.1000 SOL`", text)
        self.assertIn("Net realized P/L: `0.1000 SOL`", text)
        self.assertIn("03 Nov 12:30", text)
        self.assertIn("Completed closes only", text)

    def test_empty_history_points_to_open_positions(self):
        text = screen_trade_history([])

        self.assertIn("No completed trades yet", text)
        self.assertIn("Open positions are available in Portfolio", text)


class TradeHistoryCallbackTests(IsolatedAsyncioTestCase):
    async def test_history_is_scoped_to_the_current_telegram_user(self):
        message = SimpleNamespace()
        query = SimpleNamespace(
            data="wins:show",
            message=message,
            from_user=SimpleNamespace(id=USER_ID),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=USER_ID),
        )
        trades = [
            make_closed_trade("WINNER", 0.2, 20.0, datetime(2026, 11, 3, 12, 30))
        ]

        with (
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
            patch(
                "bot.handlers.callbacks.get_trade_history",
                new_callable=AsyncMock,
                return_value=trades,
            ) as get_history,
            patch(
                "bot.handlers.callbacks._edit",
                new_callable=AsyncMock,
            ) as edit,
        ):
            await handle_callback(update, SimpleNamespace())
            await asyncio.sleep(0)

        get_history.assert_awaited_once_with(USER_ID, 13, 0)
        text, markup = edit.await_args.args[1:3]
        self.assertIn("WINNER", text)
        self.assertEqual(
            markup.inline_keyboard[0][0].callback_data,
            "wins:show",
        )

    async def test_history_can_browse_older_completed_trades(self):
        query = SimpleNamespace(
            data="wins:show:24",
            message=SimpleNamespace(),
            from_user=SimpleNamespace(id=USER_ID),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=USER_ID),
        )
        trades = [
            make_closed_trade(
                f"TOKEN{i}",
                0.1,
                10.0,
                datetime(2026, 11, 3, 12, 30),
            )
            for i in range(13)
        ]

        with (
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
            patch(
                "bot.handlers.callbacks.get_trade_history",
                new_callable=AsyncMock,
                return_value=trades,
            ) as get_history,
            patch(
                "bot.handlers.callbacks._edit",
                new_callable=AsyncMock,
            ) as edit,
        ):
            await handle_callback(update, SimpleNamespace())
            await asyncio.sleep(0)

        get_history.assert_awaited_once_with(USER_ID, 13, 24)
        text, markup = edit.await_args.args[1:3]
        self.assertIn("Page 3", text)
        self.assertEqual(
            markup.inline_keyboard[0][0].callback_data,
            "wins:show:24",
        )
        self.assertEqual(
            markup.inline_keyboard[1][0].callback_data,
            "wins:show:12",
        )
        self.assertEqual(
            markup.inline_keyboard[1][1].callback_data,
            "wins:show:36",
        )
