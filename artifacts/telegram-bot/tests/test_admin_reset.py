import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot.handlers.admin import (
    cmd_resetuser,
    handle_admin_reset_callback,
    parse_target_telegram_id,
    normalize_target_username,
)
from bot import database
from bot.database import UserResetConflictError
from bot.state import (
    active_photo_screens,
    active_screen_messages,
    alert_subscribers,
    clear_user_state,
    cooldowns,
    last_known_tracked_balance,
    pending_flows,
    registered_users,
    snipe_mode_active,
    sniper_configs,
    token_lookup_generations,
    tracked_wallet_address,
    wallet_generated,
)


RESET_COUNTS = {
    "bot_users": 1,
    "bot_user_settings": 0,
    "custom_snipe_minimums": 0,
    "bot_accounts": 1,
    "bot_transactions": 2,
    "bot_manual_payouts": 0,
    "copy_trades": 0,
    "dca_setups": 0,
    "limit_orders": 0,
    "positions": 0,
    "snipers": 1,
    "trades": 2,
}


class AdminResetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner_id = 1001

    def test_normalize_target_accepts_plain_at_and_link_usernames(self):
        self.assertEqual(normalize_target_username("senpaipl9l"), "senpaipl9l")
        self.assertEqual(normalize_target_username("@SenPaIpl9L"), "senpaipl9l")
        self.assertEqual(
            normalize_target_username("<t.me/aliymolly >"),
            "aliymolly",
        )
        self.assertEqual(
            normalize_target_username("https://t.me/AliYMolly/"),
            "aliymolly",
        )
        self.assertIsNone(normalize_target_username("t.me/aliymolly/other"))

    def test_parse_target_accepts_positive_numeric_telegram_ids(self):
        self.assertEqual(parse_target_telegram_id("7118409704"), 7118409704)
        self.assertIsNone(parse_target_telegram_id("0"))
        self.assertIsNone(parse_target_telegram_id("@7118409704"))

    async def test_non_owner_is_ignored_without_database_or_reply(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=2002, username="someone"),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=message,
        )
        context = SimpleNamespace(args=["t.me/aliymolly"], application=SimpleNamespace(bot_data={}))

        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch("bot.handlers.admin.find_user_ids_by_username", new_callable=AsyncMock) as lookup,
        ):
            await cmd_resetuser(update, context)

        lookup.assert_not_awaited()
        message.reply_text.assert_not_awaited()

    async def test_owner_gets_counts_and_confirmation_button(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=self.owner_id, username="owner"),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=message,
        )
        context = SimpleNamespace(
            args=["t.me/aliymolly"],
            application=SimpleNamespace(bot_data={}),
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
                return_value=[9876],
            ),
            patch(
                "bot.handlers.admin.get_user_reset_counts",
                new_callable=AsyncMock,
                return_value=RESET_COUNTS,
            ),
        ):
            await cmd_resetuser(update, context)

        text = message.reply_text.await_args.args[0]
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        self.assertIn("Account and balance rows: 1", text)
        self.assertIn("The shared wallet", text)
        self.assertEqual(len(markup.inline_keyboard[0]), 2)
        self.assertTrue(markup.inline_keyboard[0][0].callback_data.startswith("adminreset:confirm:"))

    async def test_duplicate_username_shows_all_ids_without_previewing_a_reset(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=self.owner_id, username="owner"),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=message,
        )
        context = SimpleNamespace(
            args=["@SenPaIpl9L"],
            application=SimpleNamespace(bot_data={}),
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
                return_value=[111, 222],
            ),
            patch(
                "bot.handlers.admin.get_user_reset_counts",
                new_callable=AsyncMock,
            ) as counts,
        ):
            await cmd_resetuser(update, context)

        self.assertIn("111, 222", message.reply_text.await_args.args[0])
        counts.assert_not_awaited()
        self.assertEqual(context.application.bot_data, {})

    async def test_missing_username_reports_no_match_without_guessing(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=self.owner_id, username="owner"),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=message,
        )
        context = SimpleNamespace(
            args=["senpaipl9l"],
            application=SimpleNamespace(bot_data={}),
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "bot.handlers.admin.get_user_reset_counts",
                new_callable=AsyncMock,
            ) as counts,
        ):
            await cmd_resetuser(update, context)

        self.assertIn("No saved account", message.reply_text.await_args.args[0])
        counts.assert_not_awaited()

    async def test_numeric_id_uses_exact_target_without_username_lookup(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=self.owner_id, username="owner"),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=message,
        )
        context = SimpleNamespace(
            args=["9876"],
            application=SimpleNamespace(bot_data={}),
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
            ) as lookup,
            patch(
                "bot.handlers.admin.get_user_reset_counts",
                new_callable=AsyncMock,
                return_value=RESET_COUNTS,
            ) as counts,
        ):
            await cmd_resetuser(update, context)

        lookup.assert_not_awaited()
        counts.assert_awaited_once_with(9876)
        self.assertIn("Reset ID 9876?", message.reply_text.await_args.args[0])

    async def test_confirm_resets_target_and_clears_only_its_runtime_state(self):
        target_id = 9876
        token = "confirm-token"
        pending = {
            token: {
                "owner_id": self.owner_id,
                "target_id": target_id,
                "display_target": "@aliymolly",
                "counts": RESET_COUNTS,
                "expires_at": float("inf"),
            }
        }
        message = SimpleNamespace(edit_message_text=AsyncMock())
        query = SimpleNamespace(
            data=f"adminreset:confirm:{token}",
            message=message,
            edit_message_text=AsyncMock(),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.owner_id),
        )
        context = SimpleNamespace(application=SimpleNamespace(bot_data={"pending_user_resets": pending}))

        registered_users.add(target_id)
        alert_subscribers.add(target_id)
        wallet_generated.add(target_id)
        snipe_mode_active.add(target_id)
        sniper_configs[target_id] = {"auto_buy": True}
        pending_flows[target_id] = {"kind": "buy"}
        active_screen_messages[target_id] = {"chat_id": 1, "message_id": 2}
        active_photo_screens.add(target_id)
        cooldowns[target_id] = 1.0
        tracked_wallet_address[target_id] = "some-address"
        tracked_wallet_address[5555] = "some-address"
        last_known_tracked_balance["some-address"] = 12.0
        previous_generation = token_lookup_generations.get(target_id, 0)

        try:
            with (
                patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
                patch(
                    "bot.handlers.admin.reset_user_account_data",
                    new_callable=AsyncMock,
                ) as reset,
            ):
                await handle_admin_reset_callback(update, context)

            reset.assert_awaited_once_with(target_id, RESET_COUNTS)
            self.assertNotIn(target_id, registered_users)
            self.assertNotIn(target_id, alert_subscribers)
            self.assertNotIn(target_id, wallet_generated)
            self.assertNotIn(target_id, snipe_mode_active)
            self.assertNotIn(target_id, sniper_configs)
            self.assertNotIn(target_id, pending_flows)
            self.assertNotIn(target_id, active_screen_messages)
            self.assertNotIn(target_id, active_photo_screens)
            self.assertNotIn(target_id, cooldowns)
            self.assertNotIn(target_id, tracked_wallet_address)
            self.assertEqual(last_known_tracked_balance["some-address"], 12.0)
            self.assertGreater(token_lookup_generations[target_id], previous_generation)
            query.edit_message_text.assert_awaited_once()
        finally:
            clear_user_state(target_id)
            tracked_wallet_address.pop(5555, None)
            last_known_tracked_balance.pop("some-address", None)
            token_lookup_generations.pop(target_id, None)

    async def test_non_owner_cannot_confirm_reset(self):
        query = SimpleNamespace(
            data="adminreset:confirm:secret-token",
            answer=AsyncMock(),
            message=SimpleNamespace(edit_message_text=AsyncMock()),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=2002),
        )
        context = SimpleNamespace(
            application=SimpleNamespace(bot_data={"pending_user_resets": {}})
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.reset_user_account_data",
                new_callable=AsyncMock,
            ) as reset,
        ):
            await handle_admin_reset_callback(update, context)

        reset.assert_not_awaited()
        query.answer.assert_not_awaited()
        query.message.edit_message_text.assert_not_awaited()


class _FakeTransaction:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        self.connection.transaction_entered = True

    async def __aexit__(self, exc_type, exc, traceback):
        self.connection.transaction_exited = True


class _FakeConnection:
    def __init__(self, counts):
        self.counts = counts
        self.executed = []
        self.transaction_entered = False
        self.transaction_exited = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    def transaction(self):
        return _FakeTransaction(self)

    async def fetchrow(self, query, user_id):
        if "SELECT telegram_id FROM bot_users" in query:
            return {"telegram_id": user_id}
        if "SELECT telegram_user_id FROM bot_accounts" in query:
            return {"telegram_user_id": user_id}
        return self.counts

    async def execute(self, query, user_id):
        self.executed.append(query)
        return "DELETE 1"


class _FakePool:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return self.connection


class UserResetTransactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_reset_deletes_only_user_tables_inside_one_transaction(self):
        connection = _FakeConnection(RESET_COUNTS)
        with patch("bot.database.pool", return_value=_FakePool(connection)):
            await database.reset_user_account_data(9876, RESET_COUNTS)

        self.assertTrue(connection.transaction_entered)
        self.assertTrue(connection.transaction_exited)
        self.assertEqual(len(connection.executed), 12)
        self.assertTrue(
            all("WHERE " in statement and "$1" in statement for statement in connection.executed)
        )
        joined = " ".join(connection.executed).lower()
        self.assertNotIn("wallets", joined)
        self.assertNotIn("delete from settings ", joined)
        self.assertIn("delete from bot_user_settings", joined)
        self.assertNotIn("notifications", joined)

    async def test_changed_counts_abort_before_any_delete(self):
        connection = _FakeConnection(RESET_COUNTS)
        expected = dict(RESET_COUNTS)
        expected["trades"] += 1
        with patch("bot.database.pool", return_value=_FakePool(connection)):
            with self.assertRaises(UserResetConflictError):
                await database.reset_user_account_data(9876, expected)

        self.assertEqual(connection.executed, [])
