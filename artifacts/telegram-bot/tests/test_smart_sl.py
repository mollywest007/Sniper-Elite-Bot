import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from bot import database
from bot.smart_sl import (
    COOLDOWN_SECONDS,
    RECOVERY_HOLD_SECONDS,
    evaluate_reentry_quote,
    effective_stop_loss_percent,
    loss_cap_sol,
    liquidity_is_safe,
    reentry_block_reason,
    stop_loss_triggered,
)


class SmartStopLossRuleTests(unittest.TestCase):
    def test_stop_loss_triggers_at_configured_percent_and_100_disables_it(self):
        self.assertFalse(stop_loss_triggered(-19.99, 20))
        self.assertTrue(stop_loss_triggered(-20, 20))
        self.assertTrue(stop_loss_triggered(-50, 50))
        self.assertFalse(stop_loss_triggered(-100, 100))

    def test_users_without_settings_keep_their_existing_position_rule(self):
        self.assertEqual(effective_stop_loss_percent(17, None), 17)
        self.assertEqual(
            effective_stop_loss_percent(17, {"stop_loss_percent": 30}),
            30,
        )

    def test_loss_cap_is_twice_the_original_stop_loss_amount(self):
        self.assertAlmostEqual(loss_cap_sol(0.1, 20), 0.04)
        self.assertEqual(loss_cap_sol(0.1, 0), 0)

    def test_reentry_limits_and_disabled_default_are_enforced(self):
        common = {
            "reentries_used": 0,
            "max_reentries": 1,
            "total_realized_loss": 0.01,
            "loss_cap": 0.04,
            "original_liquidity": 1000,
        }
        self.assertEqual(
            reentry_block_reason(enabled=False, **common),
            "re-entry is OFF",
        )
        self.assertEqual(
            reentry_block_reason(
                enabled=True,
                **{**common, "reentries_used": 1},
            ),
            "maximum re-entries reached",
        )
        self.assertEqual(
            reentry_block_reason(
                enabled=True,
                **{**common, "total_realized_loss": 0.04},
            ),
            "total loss cap reached",
        )
        self.assertIsNone(reentry_block_reason(enabled=True, **common))

    def test_recovery_requires_ten_percent_rise_held_for_five_minutes(self):
        now = datetime.now(timezone.utc)
        state = {
            "stop_out_price": 10,
            "expires_at": now + timedelta(hours=1),
            "next_reentry_at": now - timedelta(seconds=COOLDOWN_SECONDS),
            "original_liquidity_usd": 1000,
            "recovery_percent": 10,
            "recovery_hold_seconds": RECOVERY_HOLD_SECONDS,
            "recovery_since": None,
        }
        first = evaluate_reentry_quote(state, 11, 1000, now)
        self.assertEqual(first["action"], "wait")
        self.assertEqual(first["recovery_since"], now)

        state["recovery_since"] = now - timedelta(seconds=RECOVERY_HOLD_SECONDS - 1)
        almost = evaluate_reentry_quote(state, 11, 1000, now)
        self.assertEqual(almost["action"], "wait")

        state["recovery_since"] = now - timedelta(seconds=RECOVERY_HOLD_SECONDS)
        confirmed = evaluate_reentry_quote(state, 11, 1000, now)
        self.assertEqual(confirmed["action"], "ready")

    def test_recovery_resets_below_threshold_and_cooldown_must_pass(self):
        now = datetime.now(timezone.utc)
        state = {
            "stop_out_price": 10,
            "expires_at": now + timedelta(hours=1),
            "next_reentry_at": now + timedelta(seconds=60),
            "original_liquidity_usd": 1000,
            "recovery_percent": 10,
            "recovery_hold_seconds": 300,
            "recovery_since": now - timedelta(minutes=10),
        }
        self.assertIsNone(
            evaluate_reentry_quote(state, 10.99, 1000, now)["recovery_since"]
        )
        state["recovery_since"] = now - timedelta(minutes=5)
        waiting = evaluate_reentry_quote(state, 11, 1000, now)
        self.assertEqual(waiting["action"], "wait")
        self.assertTrue(waiting["recovery_confirmed"])

    def test_liquidity_drop_cancels_and_unknown_baseline_is_not_safe(self):
        self.assertTrue(liquidity_is_safe(1000, 500))
        self.assertFalse(liquidity_is_safe(1000, 499))
        self.assertFalse(liquidity_is_safe(0, 5000))

    def test_reentry_window_expiry_cancels(self):
        now = datetime.now(timezone.utc)
        result = evaluate_reentry_quote(
            {
                "stop_out_price": 10,
                "expires_at": now - timedelta(seconds=1),
                "original_liquidity_usd": 1000,
                "next_reentry_at": now,
            },
            12,
            1000,
            now,
        )
        self.assertEqual(result["action"], "cancel")
        self.assertIn("expired", result["reason"])


class _AsyncContext:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, exc_type, exc, traceback):
        return None


class _SmartReentryDatabase:
    def __init__(self):
        self.balance = Decimal("5.000000000")
        self.next_position_id = 80
        now = datetime.now(timezone.utc)
        self.state = {
            "id": 4,
            "telegram_user_id": 123,
            "contract_address": "token",
            "token_symbol": "TEST",
            "status": "reentry_pending",
            "reentry_amount_sol": Decimal("0.100000000"),
            "original_invested_sol": Decimal("0.100000000"),
            "initial_invested_sol": Decimal("0.100000000"),
            "original_liquidity_usd": Decimal("1000"),
            "reentry_enabled": True,
            "stop_loss_percent": Decimal("20"),
            "take_profit_percent": Decimal("50"),
            "auto_sell": True,
            "slippage_percent": Decimal("10"),
            "priority_fee": "auto",
            "max_reentries": 1,
            "reentries_used": 0,
            "total_realized_loss": Decimal("0"),
            "loss_cap_sol": Decimal("0.04"),
            "stop_out_price": Decimal("1"),
            "recovery_since": now - timedelta(minutes=10),
            "next_reentry_at": now - timedelta(minutes=3),
            "expires_at": now + timedelta(hours=1),
            "recovery_percent": Decimal("10"),
            "recovery_hold_seconds": 300,
            "further_drop_recorded": False,
        }

    def acquire(self):
        return _AsyncContext(self)

    def transaction(self):
        return _AsyncContext(self)

    async def fetchrow(self, query, *args):
        if "FROM telegram_user_blocks" in query:
            return None
        if "SELECT * FROM smart_sl_state" in query:
            if self.state["status"] == "reentry_pending":
                return dict(self.state)
            return None
        if "SELECT minimum_balance_sol FROM custom_snipe_minimums" in query:
            return None
        if "SELECT balance_sol, wallet_id FROM bot_accounts" in query:
            return {"balance_sol": self.balance, "wallet_id": 1}
        if "UPDATE bot_accounts" in query:
            amount = Decimal(str(args[0]))
            if self.balance < amount:
                return None
            self.balance -= amount
            return {"balance_sol": self.balance}
        if "INSERT INTO positions" in query:
            self.next_position_id += 1
            return {"id": self.next_position_id}
        raise AssertionError(f"Unexpected fetchrow: {query}")

    async def execute(self, query, *args):
        if "UPDATE smart_sl_state" in query and "SET status='open'" in query:
            self.state["status"] = "open"
            self.state["current_position_id"] = args[1]
            self.state["reentries_used"] += 1
        return "OK"


class SmartReentryIdempotencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_pending_restart_rechecks_recovery_before_buying(self):
        fake_db = _SmartReentryDatabase()
        market = {"price_sol": 1.05, "liquidity": 1000, "symbol": "TEST"}
        with patch("bot.database.pool", return_value=fake_db):
            result = await database.execute_smart_reentry(123, "token", market)

        self.assertEqual(result["action"], "wait")
        self.assertEqual(fake_db.balance, Decimal("5.000000000"))

    async def test_retry_after_restart_does_not_buy_twice(self):
        fake_db = _SmartReentryDatabase()
        market = {"price_sol": 2.0, "liquidity": 1000, "symbol": "TEST"}
        with patch("bot.database.pool", return_value=fake_db):
            first = await database.execute_smart_reentry(123, "token", market)
            retry = await database.execute_smart_reentry(123, "token", market)

        self.assertEqual(first["action"], "bought")
        self.assertIsNone(retry)
        self.assertEqual(fake_db.state["reentries_used"], 1)
        self.assertEqual(fake_db.balance, Decimal("4.900000000"))
