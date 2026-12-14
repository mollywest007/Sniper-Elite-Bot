import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot.handlers.admin import (
    cmd_clearmin,
    cmd_listmin,
    cmd_setmin,
    handle_admin_minimum_callback,
)


class AdminSnipeMinimumTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner_id = 1001

    def _update(self, user_id, args, username=None, chat_type="private"):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=user_id, username=username),
            effective_chat=SimpleNamespace(type=chat_type),
            effective_message=message,
        )
        context = SimpleNamespace(
            args=args,
            application=SimpleNamespace(bot_data={}),
        )
        return update, context, message

    async def test_non_owner_is_silently_ignored(self):
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
        ):
            for handler, args in (
                (cmd_setmin, ["1234", "5"]),
                (cmd_clearmin, ["1234"]),
                (cmd_listmin, []),
            ):
                update, context, message = self._update(2002, args)
                with (
                    patch(
                        "bot.handlers.admin.get_user_balance",
                        new_callable=AsyncMock,
                    ) as get_balance,
                    patch(
                        "bot.handlers.admin.list_custom_snipe_minimums",
                        new_callable=AsyncMock,
                    ) as list_minimums,
                ):
                    await handler(update, context)
                message.reply_text.assert_not_awaited()
                get_balance.assert_not_awaited()
                list_minimums.assert_not_awaited()

    async def test_username_match_shows_id_balance_and_confirm_button(self):
        update, context, message = self._update(
            self.owner_id,
            ["@SomeUser", "5.25"],
            username="owner",
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
                return_value=[9876],
            ) as lookup,
            patch(
                "bot.handlers.admin.get_user_balance",
                new_callable=AsyncMock,
                return_value=3.5,
            ),
            patch(
                "bot.handlers.admin.get_custom_snipe_minimum",
                new_callable=AsyncMock,
                return_value=Decimal("4"),
            ),
        ):
            await cmd_setmin(update, context)

        lookup.assert_awaited_once_with("someuser")
        text = message.reply_text.await_args.args[0]
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        self.assertIn("ID 9876", text)
        self.assertIn("3.500000000 SOL", text)
        self.assertIn("New minimum: 5.250000000 SOL", text)
        self.assertEqual(len(markup.inline_keyboard[0]), 2)
        self.assertTrue(
            markup.inline_keyboard[0][0].callback_data.startswith("adminmin:confirm:")
        )

    async def test_numeric_id_does_not_lookup_username(self):
        update, context, _ = self._update(self.owner_id, ["9876", "2"])
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.find_user_ids_by_username",
                new_callable=AsyncMock,
            ) as lookup,
            patch(
                "bot.handlers.admin.get_user_balance",
                new_callable=AsyncMock,
                return_value=0,
            ),
            patch(
                "bot.handlers.admin.get_custom_snipe_minimum",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            await cmd_setmin(update, context)
        lookup.assert_not_awaited()

    async def test_missing_or_duplicate_username_never_guesses(self):
        for matches, expected in (([], "No saved account"), ([111, 222], "111, 222")):
            update, context, message = self._update(
                self.owner_id,
                ["SameName", "5"],
                username="owner",
            )
            with (
                patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
                patch(
                    "bot.handlers.admin.find_user_ids_by_username",
                    new_callable=AsyncMock,
                    return_value=matches,
                ),
                patch(
                    "bot.handlers.admin.get_user_balance",
                    new_callable=AsyncMock,
                ) as get_balance,
            ):
                await cmd_setmin(update, context)
            self.assertIn(expected, message.reply_text.await_args.args[0])
            get_balance.assert_not_awaited()

    async def test_invalid_amount_is_rejected(self):
        for amount in ("0", "-1", "NaN", "Infinity", "1.0000000001"):
            update, context, message = self._update(
                self.owner_id,
                ["9876", amount],
            )
            with (
                patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
                patch(
                    "bot.handlers.admin.get_user_balance",
                    new_callable=AsyncMock,
                ) as get_balance,
            ):
                await cmd_setmin(update, context)
            self.assertIn("positive SOL amount", message.reply_text.await_args.args[0])
            get_balance.assert_not_awaited()

    async def test_confirm_saves_only_after_owner_button_tap(self):
        token = "set-confirm-token"
        pending = {
            token: {
                "owner_id": self.owner_id,
                "target_id": 9876,
                "display_target": "@someuser",
                "action": "set",
                "minimum": Decimal("5.25"),
                "expires_at": float("inf"),
            }
        }
        query = SimpleNamespace(
            data=f"adminmin:confirm:{token}",
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
            message=SimpleNamespace(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.owner_id),
        )
        context = SimpleNamespace(application=SimpleNamespace(bot_data={
            "pending_snipe_minimums": pending,
        }))
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.set_custom_snipe_minimum",
                new_callable=AsyncMock,
            ) as save,
        ):
            await handle_admin_minimum_callback(update, context)

        save.assert_awaited_once_with(9876, Decimal("5.25"))
        query.edit_message_text.assert_awaited_once()
        self.assertFalse(pending)

    async def test_non_owner_cannot_confirm(self):
        query = SimpleNamespace(
            data="adminmin:confirm:secret",
            answer=AsyncMock(),
            message=SimpleNamespace(edit_message_text=AsyncMock()),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=2002),
        )
        context = SimpleNamespace(
            application=SimpleNamespace(bot_data={"pending_snipe_minimums": {}})
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.set_custom_snipe_minimum",
                new_callable=AsyncMock,
            ) as save,
        ):
            await handle_admin_minimum_callback(update, context)
        save.assert_not_awaited()
        query.answer.assert_not_awaited()

    async def test_clearmin_and_listmin_are_owner_only(self):
        update, context, message = self._update(self.owner_id, ["9876"])
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.get_user_balance",
                new_callable=AsyncMock,
                return_value=2,
            ),
            patch(
                "bot.handlers.admin.get_custom_snipe_minimum",
                new_callable=AsyncMock,
                return_value=Decimal("5"),
            ),
        ):
            await cmd_clearmin(update, context)
        self.assertIn("After clearing: global minimum 4.0000 SOL", message.reply_text.await_args.args[0])
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        callback_data = markup.inline_keyboard[0][0].callback_data
        self.assertTrue(callback_data.startswith("adminmin:confirm:"))
        query = SimpleNamespace(
            data=callback_data,
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
            message=SimpleNamespace(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.owner_id),
        )
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.clear_custom_snipe_minimum",
                new_callable=AsyncMock,
            ) as clear,
        ):
            await handle_admin_minimum_callback(update, context)
        clear.assert_awaited_once_with(9876)
        self.assertIn("global 4.0000 SOL", query.edit_message_text.await_args.args[0])

        update, context, message = self._update(self.owner_id, [])
        with (
            patch("bot.handlers.admin.BOT_ADMIN_TELEGRAM_ID", self.owner_id),
            patch(
                "bot.handlers.admin.list_custom_snipe_minimums",
                new_callable=AsyncMock,
                return_value=[{
                    "telegram_user_id": 9876,
                    "minimum_balance_sol": Decimal("5.25"),
                    "username": "someuser",
                }],
            ),
        ):
            await cmd_listmin(update, context)
        self.assertIn("@someuser", message.reply_text.await_args.args[0])
        self.assertIn("5.250000000 SOL", message.reply_text.await_args.args[0])

