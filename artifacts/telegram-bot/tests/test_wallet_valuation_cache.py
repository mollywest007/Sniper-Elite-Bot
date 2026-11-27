from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot.database import get_wallet_valuation


POSITIONS = [
    {"value_sol": 2.5, "pnl_sol": 0.5},
]


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows

    async def fetch(self, query, user_id):
        return self.rows

    async def fetchrow(self, query, user_id):
        return self.rows[0] if self.rows else None


class FakeAcquire:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakePool:
    def __init__(self, rows):
        self.connection = FakeConnection(rows)

    def acquire(self):
        return FakeAcquire(self.connection)


class WalletValuationCacheTests(IsolatedAsyncioTestCase):
    async def test_screen_valuation_uses_saved_positions_without_market_calls(self):
        with (
            patch(
                "bot.database.ensure_bot_user",
                new_callable=AsyncMock,
            ) as ensure_user,
            patch(
                "bot.database.pool",
                return_value=FakePool([
                    {
                        "account_balance_sol": 4.0,
                        "id": 11,
                        "value_sol": 2.5,
                        "pnl_sol": 0.5,
                    },
                ]),
            ),
            patch(
                "bot.database.refresh_user_positions",
                new_callable=AsyncMock,
            ) as refresh_positions,
        ):
            valuation = await get_wallet_valuation(123)

        ensure_user.assert_awaited_once_with(123)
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
                "bot.database.pool",
                return_value=FakePool([
                    {
                        "account_balance_sol": 4.0,
                        "id": 11,
                        "value_sol": 2.5,
                        "pnl_sol": 0.5,
                    },
                ]),
            ),
        ):
            valuation = await get_wallet_valuation(123, ensure_user=False)

        ensure_user.assert_not_awaited()
        self.assertEqual(valuation["total_value"], 6.5)

    async def test_summary_screen_reads_aggregated_values_without_position_rows(self):
        with (
            patch(
                "bot.database.ensure_bot_user",
                new_callable=AsyncMock,
            ) as ensure_user,
            patch(
                "bot.database.pool",
                return_value=FakePool([{
                    "account_balance_sol": 4.0,
                    "positions_value": 2.5,
                    "unrealized_pnl": 0.5,
                }]),
            ),
        ):
            valuation = await get_wallet_valuation(
                123,
                ensure_user=False,
                summary_only=True,
            )

        ensure_user.assert_not_awaited()
        self.assertEqual(valuation["positions"], [])
        self.assertEqual(valuation["positions_value"], 2.5)
        self.assertEqual(valuation["unrealized_pnl"], 0.5)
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
