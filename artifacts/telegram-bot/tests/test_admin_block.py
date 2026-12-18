import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot.handlers.admin import (
    cmd_block,
    cmd_blocked,
    cmd_unblock,
    handle_admin_block_callback,
)
from bot.state import alert_subscribers


class AdminBlockTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner_id = 1001

    def _update(self, message, user_id=None, username="owner"):
        return SimpleNamespace(
            effective_user=SimpleNamespace(
                id=self.owner_id if user_id is None else user_id,
                username=username,
            ),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=message,
        )

    async def test_non_owner_is_ignored_without_lookup_or_reply(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(args=["@someone"], application=SimpleNamespace(bot_data={}))
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch("bot.handlers.admin.find_user_ids_by_username", new_callable=AsyncMock) as lookup,
            patch("bot.handlers.admin.is_user_blocked", new_callable=AsyncMock) as is_blocked,
        ):
            await cmd_block(self._update(message, user_id=2002), context)

        lookup.assert_not_awaited()
        is_blocked.assert_not_awaited()
        message.reply_text.assert_not_awaited()

    async def test_owner_cannot_block_own_numeric_id_or_username(self):
        for target in (str(self.owner_id), "@OWNER"):
            with self.subTest(target=target):
                message = SimpleNamespace(reply_text=AsyncMock())
                context = SimpleNamespace(args=[target], application=SimpleNamespace(bot_data={}))
                with (
                    patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
                    patch("bot.handlers.admin.is_user_blocked", new_callable=AsyncMock) as is_blocked,
                ):
                    await cmd_block(self._update(message), context)
                self.assertIn("cannot block your own", message.reply_text.await_args.args[0])
                is_blocked.assert_not_awaited()

    async def test_username_is_resolved_exactly_and_preview_shows_balance_and_trades(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(
            args=["@SeNpAiPl9L", "stop", "spam"],
            application=SimpleNamespace(bot_data={}),
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
                return_value=[2345],
            ) as lookup,
            patch(
                "bot.handlers.admin.is_user_blocked",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "bot.handlers.admin.get_user_block_preview",
                new_callable=AsyncMock,
                return_value={
                    "username": "senpaipl9l",
                    "balance_sol": "3.125",
                    "open_positions": 2,
                },
            ),
        ):
            await cmd_block(self._update(message), context)

        lookup.assert_awaited_once_with("senpaipl9l")
        text = message.reply_text.await_args.args[0]
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        self.assertIn("Telegram ID: 2345", text)
        self.assertIn("Username: @senpaipl9l", text)
        self.assertIn("Current balance: 3.125000000 SOL", text)
        self.assertIn("2 open position(s)", text)
        self.assertIn("Reason: stop spam", text)
        buttons = [button for row in markup.inline_keyboard for button in row]
        self.assertIn("adminblock:monitor:", buttons[0].callback_data)
        self.assertIn("adminblock:alone:", buttons[1].callback_data)
        self.assertIn("adminblock:cancel:", buttons[2].callback_data)
        self.assertIn("default", buttons[0].text)

    async def test_duplicate_username_never_shows_a_target_confirmation(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(args=["aliymolly"], application=SimpleNamespace(bot_data={}))
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
                return_value=[2345, 3456],
            ),
            patch(
                "bot.handlers.admin.get_user_block_preview",
                new_callable=AsyncMock,
            ) as preview,
        ):
            await cmd_block(self._update(message), context)
        self.assertIn("2345, 3456", message.reply_text.await_args.args[0])
        preview.assert_not_awaited()
        self.assertEqual(context.application.bot_data, {})

    async def test_numeric_id_is_used_without_username_guessing(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(args=["2345"], application=SimpleNamespace(bot_data={}))
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
            ) as lookup,
            patch(
                "bot.handlers.admin.is_user_blocked",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "bot.handlers.admin.get_user_block_preview",
                new_callable=AsyncMock,
                return_value={
                    "username": None,
                    "balance_sol": 0,
                    "open_positions": 0,
                },
            ),
        ):
            await cmd_block(self._update(message), context)

        lookup.assert_not_awaited()
        self.assertIn("Telegram ID: 2345", message.reply_text.await_args.args[0])
        self.assertIn("Username: not saved", message.reply_text.await_args.args[0])

    async def test_block_confirmation_only_adds_block_and_can_leave_trades_alone(self):
        token = "confirm-token"
        pending = {
            token: {
                "owner_id": self.owner_id,
                "target_id": 2345,
                "username_at_block": "user_name",
                "display_target": "@user_name",
                "reason": "requested",
                "expires_at": float("inf"),
            }
        }
        query_message = SimpleNamespace(edit_message_text=AsyncMock())
        query = SimpleNamespace(
            data=f"adminblock:alone:{token}",
            message=query_message,
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.owner_id),
            effective_chat=SimpleNamespace(type="private"),
        )
        context = SimpleNamespace(application=SimpleNamespace(bot_data={"pending_user_blocks": pending}))
        alert_subscribers.add(2345)
        try:
            with (
                patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
                patch(
                    "bot.handlers.admin.create_user_block",
                    new_callable=AsyncMock,
                    return_value=True,
                ) as create_block,
                patch(
                    "bot.handlers.admin.remove_user_block",
                    new_callable=AsyncMock,
                ) as remove_block,
                patch(
                    "bot.handlers.admin.reset_user_account_data",
                    new_callable=AsyncMock,
                ) as reset,
            ):
                await handle_admin_block_callback(update, context)

            create_block.assert_awaited_once_with(2345, "user_name", "requested", False)
            remove_block.assert_not_awaited()
            reset.assert_not_awaited()
            self.assertNotIn(2345, alert_subscribers)
            self.assertIn("left alone", query.edit_message_text.await_args.args[0])
        finally:
            alert_subscribers.discard(2345)

    async def test_block_default_keeps_open_trade_monitoring_enabled(self):
        token = "default-token"
        pending = {
            token: {
                "owner_id": self.owner_id,
                "target_id": 2345,
                "username_at_block": None,
                "display_target": "ID 2345",
                "reason": None,
                "expires_at": float("inf"),
            }
        }
        query = SimpleNamespace(
            data=f"adminblock:monitor:{token}",
            message=SimpleNamespace(edit_message_text=AsyncMock()),
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.owner_id),
            effective_chat=SimpleNamespace(type="private"),
        )
        context = SimpleNamespace(application=SimpleNamespace(bot_data={"pending_user_blocks": pending}))
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.create_user_block",
                new_callable=AsyncMock,
                return_value=True,
            ) as create_block,
        ):
            await handle_admin_block_callback(update, context)
        create_block.assert_awaited_once_with(2345, None, None, True)

    async def test_unblock_requires_confirmation_then_removes_only_block(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(
            args=["2345"],
            application=SimpleNamespace(bot_data={}),
        )
        block = {
            "username_at_block": "user_name",
            "reason": "requested",
            "blocked_at": datetime.now(timezone.utc),
            "monitor_open_trades": True,
        }
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch("bot.handlers.admin.get_user_block", new_callable=AsyncMock, return_value=block),
        ):
            await cmd_unblock(self._update(message), context)
        self.assertIn("Remove the block", message.reply_text.await_args.args[0])
        self.assertTrue(message.reply_text.await_args.kwargs["reply_markup"])

        token, pending_item = next(iter(context.application.bot_data["pending_user_blocks"].items()))
        query_message = SimpleNamespace(edit_message_text=AsyncMock())
        query = SimpleNamespace(
            data=f"adminblock:unblock:{token}",
            message=query_message,
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )
        callback_update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.owner_id),
            effective_chat=SimpleNamespace(type="private"),
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.remove_user_block",
                new_callable=AsyncMock,
                return_value=True,
            ) as remove_block,
        ):
            await handle_admin_block_callback(
                callback_update,
                SimpleNamespace(application=SimpleNamespace(bot_data={"pending_user_blocks": {token: pending_item}})),
            )
        remove_block.assert_awaited_once_with(2345)
        self.assertIn("unblocked", query.edit_message_text.await_args.args[0])

    async def test_blocked_list_shows_date_and_reason(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(application=SimpleNamespace(bot_data={}))
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.list_user_blocks",
                new_callable=AsyncMock,
                return_value=[{
                    "telegram_user_id": 2345,
                    "username_at_block": "user_name",
                    "reason": "spam",
                    "blocked_at": datetime(2026, 12, 18, tzinfo=timezone.utc),
                    "monitor_open_trades": True,
                }],
            ),
        ):
            await cmd_blocked(self._update(message), context)
        text = message.reply_text.await_args.args[0]
        self.assertIn("@user_name", text)
        self.assertIn("2026-12-18", text)
        self.assertIn("spam", text)
        self.assertIn("open trades monitored", text)
