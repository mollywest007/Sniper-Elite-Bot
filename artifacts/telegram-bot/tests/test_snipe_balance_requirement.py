from types import SimpleNamespace
from decimal import Decimal
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot import database
from bot.config import MINIMUM_SNIPE_BALANCE_SOL
from bot.handlers.callbacks import _execute_buy as execute_callback_buy


class FakeMessage:
    def __init__(self):
        self.reply_text = AsyncMock()
        self.chat = SimpleNamespace(send_message=AsyncMock())
        self.delete = AsyncMock()


class FakeTransaction:
    async def __aenter__(self):
        return None

    async def __aexit__(self, exc_type, exc, traceback):
        return None


class FakeConnection:
    def __init__(self):
        self.fetchrow_calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    def transaction(self):
        return FakeTransaction()

    async def fetchrow(self, query, *args):
        self.fetchrow_calls.append((query, args))
        if "UPDATE bot_accounts" in query:
            return {"balance_sol": Decimal("9")}
        return {"id": 17}

    async def execute(self, query, *args):
        return "INSERT 0 1"


class FakePool:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return self.connection


class SnipeBalanceRequirementTests(IsolatedAsyncioTestCase):
    def test_requirement_is_four_sol(self):
        self.assertEqual(MINIMUM_SNIPE_BALANCE_SOL, 4.0)

    async def test_callback_flow_shows_requirement_below_four_sol(self):
        message = FakeMessage()
        query = SimpleNamespace(message=message)

        with patch(
            "bot.handlers.callbacks.get_user_balance",
            new_callable=AsyncMock,
            return_value=3.99,
        ), patch(
            "bot.handlers.callbacks.get_custom_snipe_minimum",
            new_callable=AsyncMock,
            return_value=None,
        ):
            await execute_callback_buy(query, 123, "token-address")

        text = message.chat.send_message.await_args.args[0]
        self.assertIn("Snipe balance requirement", text)
        self.assertIn("4.0000 SOL", text)
        self.assertIn("Sorry to our current users for this change.", text)
        self.assertIn("Markets move fast", text)

    async def test_callback_flow_does_not_show_requirement_at_four_sol(self):
        message = FakeMessage()
        query = SimpleNamespace(message=message)

        with (
            patch(
                "bot.handlers.callbacks.get_user_balance",
                new_callable=AsyncMock,
                return_value=4.0,
            ),
            patch(
                "bot.handlers.callbacks.get_custom_snipe_minimum",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                "bot.handlers.callbacks.get_smart_sl_settings",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                "bot.handlers.callbacks.get_wallet",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            await execute_callback_buy(query, 123, "token-address")

        text = message.chat.send_message.await_args.args[0]
        self.assertNotIn("Snipe balance requirement", text)
        self.assertIn("shared Solana wallet is not configured yet", text)

    async def test_custom_minimum_replaces_global_threshold(self):
        message = FakeMessage()
        query = SimpleNamespace(message=message)

        with (
            patch(
                "bot.handlers.callbacks.get_user_balance",
                new_callable=AsyncMock,
                return_value=3.0,
            ),
            patch(
                "bot.handlers.callbacks.get_custom_snipe_minimum",
                new_callable=AsyncMock,
                return_value=2.5,
            ),
            patch(
                "bot.handlers.callbacks.get_smart_sl_settings",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                "bot.handlers.callbacks.get_wallet",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            await execute_callback_buy(query, 123, "token-address")

        text = message.chat.send_message.await_args.args[0]
        self.assertNotIn("Snipe balance requirement", text)
        self.assertIn("shared Solana wallet is not configured yet", text)

    async def test_custom_minimum_message_shows_custom_threshold(self):
        message = FakeMessage()
        query = SimpleNamespace(message=message)

        with (
            patch(
                "bot.handlers.callbacks.get_user_balance",
                new_callable=AsyncMock,
                return_value=3.99,
            ),
            patch(
                "bot.handlers.callbacks.get_custom_snipe_minimum",
                new_callable=AsyncMock,
                return_value=5,
            ),
        ):
            await execute_callback_buy(query, 123, "token-address")

        text = message.chat.send_message.await_args.args[0]
        self.assertIn("5.0000 SOL", text)
        self.assertNotIn("4.0000 SOL", text)

    async def test_transactional_buy_uses_custom_minimum(self):
        connection = FakeConnection()
        with (
            patch("bot.database.ensure_bot_user", new_callable=AsyncMock),
            patch("bot.database.pool", return_value=FakePool(connection)),
        ):
            await database.execute_user_trade(
                user_id=123,
                wallet_id=4,
                contract_address="token-address",
                amount_sol=0.5,
                slippage_percent=10,
                priority_fee="medium",
                tx_hash="test-hash",
                market={"price_sol": 0.01, "symbol": "T", "name": "Token"},
                minimum_balance_sol=Decimal("2.5"),
            )

        update_query, update_args = connection.fetchrow_calls[0]
        self.assertIn("balance_sol >= $3", update_query)
        self.assertEqual(update_args[2], Decimal("2.5"))
