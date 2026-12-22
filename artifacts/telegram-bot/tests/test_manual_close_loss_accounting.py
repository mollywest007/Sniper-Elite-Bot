from decimal import Decimal
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from bot.database import settle_position_if_triggered


USER_ID = 246810
POSITION_ID = 41


class AsyncContext:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class ManualCloseLossAccountingTests(IsolatedAsyncioTestCase):
    async def test_opted_in_smart_stop_loss_runs_when_legacy_auto_sell_is_off(self):
        position = {
            "id": POSITION_ID,
            "telegram_user_id": USER_ID,
            "wallet_id": 7,
            "token_symbol": "TEST",
            "token_name": "Test Token",
            "contract_address": "11111111111111111111111111111111",
            "amount_tokens": 100,
            "invested_sol": Decimal("1"),
            "entry_price_sol": 0.01,
            "take_profit_percent": 50,
            "stop_loss_percent": 20,
            "auto_sell": False,
        }
        connection = Mock()
        connection.transaction = Mock(return_value=AsyncContext(None))
        connection.fetchrow = AsyncMock(
            side_effect=[
                position,
                None,
                {"balance_sol": Decimal("4.8")},
            ]
        )
        connection.execute = AsyncMock()
        fake_pool = Mock()
        fake_pool.acquire = Mock(return_value=AsyncContext(connection))

        with patch("bot.database.pool", return_value=fake_pool):
            result = await settle_position_if_triggered(
                POSITION_ID,
                0.008,
                {"market_cap": 10_000, "liquidity": 5_000},
                user_id=USER_ID,
                smart_sl_settings={
                    "stop_loss_percent": 20,
                    "reentry_enabled": False,
                    "max_reentries": 1,
                },
            )

        self.assertEqual(result["reason"], "stop_loss")
        self.assertAlmostEqual(result["pnl_percent"], -20)

    async def test_users_without_smart_settings_keep_legacy_auto_sell_off(self):
        position = {
            "id": POSITION_ID,
            "telegram_user_id": USER_ID,
            "wallet_id": 7,
            "token_symbol": "TEST",
            "token_name": "Test Token",
            "contract_address": "11111111111111111111111111111111",
            "amount_tokens": 100,
            "invested_sol": Decimal("1"),
            "entry_price_sol": 0.01,
            "take_profit_percent": 50,
            "stop_loss_percent": 20,
            "auto_sell": False,
        }
        connection = Mock()
        connection.transaction = Mock(return_value=AsyncContext(None))
        connection.fetchrow = AsyncMock(return_value=position)
        connection.execute = AsyncMock()
        fake_pool = Mock()
        fake_pool.acquire = Mock(return_value=AsyncContext(connection))

        with patch("bot.database.pool", return_value=fake_pool):
            result = await settle_position_if_triggered(
                POSITION_ID,
                0.008,
                {"market_cap": 10_000, "liquidity": 5_000},
                user_id=USER_ID,
            )

        self.assertIsNone(result)
        self.assertEqual(connection.fetchrow.await_count, 1)

    async def settle_at_price(self, current_price_sol, balance_after):
        position = {
            "id": POSITION_ID,
            "telegram_user_id": USER_ID,
            "wallet_id": 7,
            "token_symbol": "TEST",
            "token_name": "Test Token",
            "contract_address": "11111111111111111111111111111111",
            # Rounded token quantity must not replace the exact SOL buy cost.
            "amount_tokens": 99.999999999,
            "invested_sol": Decimal("1.000000000"),
            "entry_price_sol": 0.01,
            "take_profit_percent": 50.0,
            "stop_loss_percent": 20.0,
            "auto_sell": True,
        }
        connection = Mock()
        connection.transaction = Mock(return_value=AsyncContext(None))
        connection.fetchrow = AsyncMock(
            side_effect=[
                position,
                {"balance_sol": Decimal(str(balance_after))},
            ]
        )
        connection.execute = AsyncMock()
        fake_pool = Mock()
        fake_pool.acquire = Mock(return_value=AsyncContext(connection))

        with patch("bot.database.pool", return_value=fake_pool):
            result = await settle_position_if_triggered(
                POSITION_ID,
                current_price_sol,
                {"market_cap": 10_000, "liquidity": 5_000},
                force=True,
                user_id=USER_ID,
            )
        return result, connection

    async def test_83_percent_loss_credits_only_remaining_17_percent(self):
        result, connection = await self.settle_at_price(
            current_price_sol=0.0017,
            balance_after=4.17,
        )

        self.assertAlmostEqual(result["value_sol"], 0.17)
        self.assertAlmostEqual(result["pnl_sol"], -0.83)
        self.assertAlmostEqual(result["pnl_percent"], -83.0)
        self.assertAlmostEqual(result["balance_sol"], 4.17)
        balance_update = connection.fetchrow.await_args_list[1]
        self.assertEqual(balance_update.args[1], "0.170000000")
        close_ledger_entry = connection.execute.await_args_list[0]
        self.assertEqual(close_ledger_entry.args[2], "0.170000000")

    async def test_profitable_close_credits_current_proceeds(self):
        result, connection = await self.settle_at_price(
            current_price_sol=0.012,
            balance_after=5.2,
        )

        self.assertAlmostEqual(result["value_sol"], 1.2)
        self.assertAlmostEqual(result["pnl_sol"], 0.2)
        self.assertAlmostEqual(result["balance_sol"], 5.2)
        balance_update = connection.fetchrow.await_args_list[1]
        self.assertEqual(balance_update.args[1], "1.200000000")
