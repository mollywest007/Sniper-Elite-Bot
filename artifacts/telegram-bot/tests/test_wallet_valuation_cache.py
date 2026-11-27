from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot.database import get_wallet_valuation


POSITIONS = [
    {"value_sol": 2.5, "pnl_sol": 0.5},
]


class WalletValuationCacheTests(IsolatedAsyncioTestCase):
    async def test_screen_valuation_uses_saved_positions_without_market_calls(self):
        with (
            patch(
                "bot.database.ensure_bot_user",
                new_callable=AsyncMock,
            ) as ensure_user,
            patch(
                "bot.database.get_positions",
                new_callable=AsyncMock,
                return_value=POSITIONS,
            ) as get_positions,
            patch(
                "bot.database.get_user_balance",
                new_callable=AsyncMock,
                return_value=4.0,
            ) as get_user_balance,
            patch(
                "bot.database.refresh_user_positions",
                new_callable=AsyncMock,
            ) as refresh_positions,
        ):
            valuation = await get_wallet_valuation(123)

        ensure_user.assert_awaited_once_with(123)
        get_positions.assert_awaited_once_with(123, ensure=False)
        get_user_balance.assert_awaited_once_with(123, ensure=False)
        refresh_positions.assert_not_awaited()
        self.assertEqual(valuation["total_value"], 6.5)
        self.assertEqual(valuation["unrealized_pnl"], 0.5)

    async def test_known_user_valuation_skips_redundant_account_setup(self):
        with (
            patch(
                "bot.database.ensure_bot_user",
                new_callable=AsyncMock,
            ) as ensure_user,
            patch(
                "bot.database.get_positions",
                new_callable=AsyncMock,
                return_value=POSITIONS,
            ),
            patch(
                "bot.database.get_user_balance",
                new_callable=AsyncMock,
                return_value=4.0,
            ),
        ):
            valuation = await get_wallet_valuation(123, ensure_user=False)

        ensure_user.assert_not_awaited()
        self.assertEqual(valuation["total_value"], 6.5)

    async def test_explicit_live_valuation_still_refreshes_positions(self):
        with (
            patch(
                "bot.database.refresh_user_positions",
                new_callable=AsyncMock,
                return_value=POSITIONS,
            ) as refresh_positions,
            patch(
                "bot.database.get_user_balance",
                new_callable=AsyncMock,
                return_value=4.0,
            ) as get_user_balance,
        ):
            valuation = await get_wallet_valuation(123, refresh_positions=True)

        refresh_positions.assert_awaited_once_with(123)
        get_user_balance.assert_awaited_once_with(123, ensure=False)
        self.assertEqual(valuation["positions_value"], 2.5)
