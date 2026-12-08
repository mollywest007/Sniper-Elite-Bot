import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from telegram.error import BadRequest, NetworkError

from bot.handlers.callbacks import _edit, handle_callback
from bot.handlers.commands import cmd_start, cmd_wallet
from bot.handlers.messages import handle_message
from bot.keyboards import kb_main
from bot.state import pending_flows, sniper_configs, wallet_generated
from bot import dashboard


class FakeMessage:
    def __init__(self):
        self.reply_text = AsyncMock()
        self.chat = SimpleNamespace(
            send_message=AsyncMock(),
            send_photo=AsyncMock(
                return_value=SimpleNamespace(
                    chat_id=123,
                    message_id=457,
                    photo=[SimpleNamespace(file_id="dashboard")],
                )
            ),
            send_document=AsyncMock(
                return_value=SimpleNamespace(
                    chat_id=123,
                    message_id=459,
                    document=SimpleNamespace(file_id="dashboard-document"),
                )
            ),
        )
        self.chat_id = 123
        self.message_id = 456
        self.photo = None
        self.edit_text = AsyncMock()
        self.edit_caption = AsyncMock()
        self.edit_media = AsyncMock(return_value=self)
        self.delete = AsyncMock()


class WalletOnboardingTests(IsolatedAsyncioTestCase):
    def setUp(self):
        dashboard._DASHBOARD_FILE_ID = None
        dashboard._DASHBOARD_DOCUMENT_FILE_ID = None
        dashboard._DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = 0.0
        self.user_id = 912345
        self.previous_wallet_state = set(wallet_generated)
        wallet_generated.clear()
        self.previous_pending_flow = pending_flows.pop(self.user_id, None)
        self.previous_sniper_config = sniper_configs.pop(self.user_id, None)

    def tearDown(self):
        wallet_generated.clear()
        wallet_generated.update(self.previous_wallet_state)
        pending_flows.pop(self.user_id, None)
        if self.previous_pending_flow is not None:
            pending_flows[self.user_id] = self.previous_pending_flow
        sniper_configs.pop(self.user_id, None)
        if self.previous_sniper_config is not None:
            sniper_configs[self.user_id] = self.previous_sniper_config

    async def test_start_keeps_new_user_unset_up(self):
        message = FakeMessage()
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=self.user_id),
            message=message,
        )

        with (
            patch("bot.handlers.commands.touch_bot_user", new_callable=AsyncMock),
            patch(
                "bot.handlers.commands.get_wallet_valuation",
                new_callable=AsyncMock,
            ) as get_valuation,
        ):
            await cmd_start(update, None)

        self.assertNotIn(self.user_id, wallet_generated)
        get_valuation.assert_not_awaited()
        sent = message.chat.send_photo.await_args.kwargs
        self.assertEqual(sent["photo"].filename, "phase-snipe-dashboard.jpg")
        self.assertEqual(
            sent["read_timeout"],
            dashboard._DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS,
        )
        self.assertIn("Wallet Setup", sent["caption"])
        button = sent["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.text, "💼 Start Your Wallet")
        self.assertEqual(button.callback_data, "wallet:show")

    async def test_main_menu_callback_sends_dashboard_image_and_buttons(self):
        message = FakeMessage()
        query = SimpleNamespace(
            data="menu:home",
            message=message,
            from_user=SimpleNamespace(id=self.user_id),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )

        with (
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
        ):
            await handle_callback(update, SimpleNamespace())
            await asyncio.sleep(0)

        sent = message.chat.send_photo.await_args.kwargs
        self.assertIn("Main Menu", sent["caption"])
        self.assertEqual(sent["photo"].filename, "phase-snipe-dashboard.jpg")
        message.edit_media.assert_not_awaited()
        message.delete.assert_awaited_once()
        self.assertEqual(
            sent["reply_markup"].inline_keyboard[0][0].callback_data,
            "wallet:show",
        )

    async def test_dashboard_refresh_edits_existing_photo_instead_of_resending(self):
        message = FakeMessage()
        message.photo = [SimpleNamespace(file_id="current-dashboard")]
        message.caption = "*Main Menu*"
        dashboard._DASHBOARD_FILE_ID = "current-dashboard"
        query = SimpleNamespace(
            data="menu:refresh",
            message=message,
            from_user=SimpleNamespace(id=self.user_id),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )

        with (
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
        ):
            await handle_callback(update, SimpleNamespace())
            await asyncio.sleep(0)

        message.edit_media.assert_awaited_once()
        message.chat.send_photo.assert_not_awaited()
        message.delete.assert_not_awaited()

    async def test_dashboard_reuses_telegram_file_id(self):
        message = FakeMessage()

        await dashboard.send_dashboard(message, self.user_id)
        await dashboard.send_dashboard(message, self.user_id)

        sent_photos = [
            call.kwargs["photo"]
            for call in message.chat.send_photo.await_args_list
        ]
        self.assertEqual(sent_photos[0].filename, "phase-snipe-dashboard.jpg")
        self.assertEqual(sent_photos[1], "dashboard")

    async def test_dashboard_home_reuses_photo_message_in_place(self):
        message = FakeMessage()
        message.photo = [SimpleNamespace(file_id="previous-dashboard")]
        dashboard._DASHBOARD_FILE_ID = "dashboard"

        sent = await dashboard.send_dashboard(
            message,
            self.user_id,
            edit_existing=True,
        )

        self.assertIs(sent, message)
        message.edit_media.assert_awaited_once()
        self.assertEqual(
            message.edit_media.await_args.kwargs["read_timeout"],
            dashboard._DASHBOARD_MEDIA_READ_TIMEOUT_SECONDS,
        )
        media = message.edit_media.await_args.kwargs["media"]
        self.assertEqual(media.media, "dashboard")
        message.chat.send_photo.assert_not_awaited()
        message.chat.send_message.assert_not_awaited()

    async def test_dashboard_recovers_file_id_from_current_home_photo(self):
        message = FakeMessage()
        message.photo = [SimpleNamespace(file_id="existing-home-photo")]
        message.caption = "*Main Menu*"

        await dashboard.send_dashboard(
            message,
            self.user_id,
            edit_existing=True,
        )

        message.edit_media.assert_awaited_once()
        media = message.edit_media.await_args.kwargs["media"]
        self.assertEqual(media.media, "existing-home-photo")
        message.chat.send_photo.assert_not_awaited()

    async def test_replacing_home_screen_caches_photo_before_return_navigation(self):
        message = FakeMessage()
        message.photo = [SimpleNamespace(file_id="existing-home-photo")]
        message.caption = "*Main Menu*"
        query = SimpleNamespace(message=message, from_user=SimpleNamespace(id=self.user_id))

        await _edit(query, "Wallet", kb_main(self.user_id))

        self.assertEqual(dashboard._DASHBOARD_FILE_ID, "existing-home-photo")
        message.chat.send_photo.assert_not_awaited()

    async def test_dashboard_retries_transient_media_error_before_text_fallback(self):
        message = FakeMessage()
        message.chat.send_photo.side_effect = NetworkError(
            "Internal Server Error (500)"
        )

        with patch("bot.dashboard.asyncio.sleep", new_callable=AsyncMock):
            await dashboard.send_dashboard(message, self.user_id)

        self.assertEqual(
            message.chat.send_photo.await_count,
            dashboard._DASHBOARD_MEDIA_ATTEMPTS,
        )
        message.chat.send_document.assert_not_awaited()
        message.chat.send_message.assert_awaited_once()
        self.assertGreater(
            dashboard._DASHBOARD_MEDIA_UNAVAILABLE_UNTIL,
            dashboard.time.monotonic(),
        )

    async def test_explicit_home_action_retries_during_media_cooldown(self):
        message = FakeMessage()
        dashboard._DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = 200.0

        with patch("bot.dashboard.time.monotonic", return_value=100.0):
            await dashboard.send_dashboard(
                message,
                self.user_id,
                force_media=True,
            )

        message.chat.send_photo.assert_awaited_once()
        message.chat.send_message.assert_not_awaited()

    async def test_dashboard_uses_document_for_photo_bad_request(self):
        message = FakeMessage()
        message.chat.send_photo.side_effect = BadRequest("unsupported photo")

        await dashboard.send_dashboard(message, self.user_id)

        message.chat.send_photo.assert_awaited_once()
        message.chat.send_document.assert_awaited_once()
        self.assertEqual(
            message.chat.send_document.await_args.kwargs["document"].filename,
            "phase-snipe-dashboard.jpg",
        )
        message.chat.send_message.assert_not_awaited()

    async def test_dashboard_skips_media_during_cooldown(self):
        message = FakeMessage()
        dashboard._DASHBOARD_MEDIA_UNAVAILABLE_UNTIL = 200.0

        with patch("bot.dashboard.time.monotonic", return_value=100.0):
            await dashboard.send_dashboard(message, self.user_id)

        message.chat.send_photo.assert_not_awaited()
        message.chat.send_document.assert_not_awaited()
        message.chat.send_message.assert_awaited_once()

    async def test_text_screen_edits_in_place_without_extra_send_or_delete(self):
        message = FakeMessage()
        message.text = "Existing wallet screen"
        query = SimpleNamespace(
            message=message,
            from_user=SimpleNamespace(id=self.user_id),
        )

        await _edit(query, "Updated wallet screen", kb_main(self.user_id))

        message.edit_text.assert_awaited_once()
        self.assertEqual(
            message.edit_text.await_args.args[0],
            "Updated wallet screen",
        )
        message.chat.send_message.assert_not_awaited()
        message.delete.assert_not_awaited()

    async def test_callback_network_error_does_not_abort_action(self):
        message = FakeMessage()
        query = SimpleNamespace(
            data="menu:home",
            message=message,
            from_user=SimpleNamespace(id=self.user_id),
            answer=AsyncMock(side_effect=NetworkError("httpx.ConnectError")),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )

        with (
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
        ):
            await handle_callback(update, SimpleNamespace())

        query.answer.assert_awaited_once()
        message.chat.send_photo.assert_awaited_once()

    async def test_wallet_command_prompts_before_activation(self):
        message = FakeMessage()
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=self.user_id),
            message=message,
        )

        with (
            patch("bot.handlers.commands.touch_bot_user", new_callable=AsyncMock),
            patch("bot.handlers.commands.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.commands.get_wallet_valuation",
                new_callable=AsyncMock,
            ) as get_valuation,
        ):
            await cmd_wallet(update, None)

        get_valuation.assert_not_awaited()
        self.assertEqual(
            message.reply_text.await_args.args[0],
            "💼 *Start Your Wallet*\n\nSet up your wallet to get started.",
        )
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        self.assertEqual(
            markup.inline_keyboard[0][0].callback_data,
            "wallet:setup:confirm",
        )
        self.assertEqual(markup.inline_keyboard[0][0].text, "✅ Start Wallet")
        self.assertNotIn(self.user_id, wallet_generated)

    async def test_confirm_activates_account_and_shows_wallet(self):
        message = FakeMessage()
        query = SimpleNamespace(
            data="wallet:setup:confirm",
            answer=AsyncMock(),
            message=message,
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )
        valuation = {
            "cash_balance": 0.0,
            "positions_value": 0.0,
            "unrealized_pnl": 0.0,
        }

        with (
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.callbacks.activate_wallet_account",
                new_callable=AsyncMock,
            ) as activate,
            patch(
                "bot.handlers.callbacks.get_wallet_valuation",
                new_callable=AsyncMock,
                return_value=valuation,
            ),
        ):
            await handle_callback(update, None)
            await asyncio.sleep(0)

        activate.assert_awaited_once_with(self.user_id)
        self.assertIn(self.user_id, wallet_generated)
        text = message.chat.send_message.await_args.args[0]
        self.assertIn("Wallet Ready", text)
        self.assertIn("Bot private key", text)
        self.assertIn("stored in the bot", text)
        self.assertIn("Available SOL", text)

    async def test_reopening_wallet_keeps_bot_key_note_visible(self):
        wallet_generated.add(self.user_id)
        message = FakeMessage()
        query = SimpleNamespace(
            data="wallet:show",
            answer=AsyncMock(),
            message=message,
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )
        valuation = {
            "cash_balance": 0.0,
            "positions_value": 0.0,
            "unrealized_pnl": 0.0,
        }

        with (
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
            patch(
                "bot.handlers.callbacks.get_wallet_valuation",
                new_callable=AsyncMock,
                return_value=valuation,
            ),
        ):
            await handle_callback(update, None)

        text = message.chat.send_message.await_args.args[0]
        self.assertIn("Wallet Ready", text)
        self.assertIn("Bot private key", text)
        self.assertIn("stored in the bot", text)

    async def test_setting_prompt_reuses_card_and_saves_its_message_id(self):
        message = FakeMessage()
        query = SimpleNamespace(
            data="sniper:set:slippage",
            answer=AsyncMock(),
            message=message,
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=self.user_id),
        )

        with (
            patch(
                "bot.handlers.callbacks._touch_user_in_background",
                new_callable=AsyncMock,
            ),
            patch("bot.handlers.callbacks.is_rate_limited", return_value=False),
        ):
            await handle_callback(update, None)
            await asyncio.sleep(0)

        message.edit_text.assert_awaited_once()
        self.assertEqual(
            pending_flows[self.user_id]["type"],
            "snipe_set_slippage",
        )
        self.assertEqual(pending_flows[self.user_id]["chat_id"], message.chat_id)
        self.assertEqual(
            pending_flows[self.user_id]["prompt_message_id"],
            message.message_id,
        )

    async def test_setting_text_is_deleted_and_settings_card_is_restored(self):
        cases = (
            ("snipe_set_slippage", "12", "12.0%"),
            ("snipe_set_tp", "65", "65.0%"),
            ("snipe_set_sl", "18", "18.0%"),
        )
        for flow_type, value, expected in cases:
            with self.subTest(flow=flow_type):
                pending_flows[self.user_id] = {
                    "type": flow_type,
                    "chat_id": 123,
                    "prompt_message_id": 456,
                }
                message = FakeMessage()
                message.text = value
                update = SimpleNamespace(
                    message=message,
                    effective_user=SimpleNamespace(id=self.user_id),
                )
                bot = SimpleNamespace(edit_message_text=AsyncMock())
                context = SimpleNamespace(bot=bot)

                with patch(
                    "bot.handlers.messages.is_rate_limited",
                    return_value=False,
                ):
                    await handle_message(update, context)

                message.delete.assert_awaited_once()
                message.reply_text.assert_not_awaited()
                bot.edit_message_text.assert_awaited_once()
                self.assertIn(expected, bot.edit_message_text.await_args.kwargs["text"])
                self.assertNotIn(self.user_id, pending_flows)
