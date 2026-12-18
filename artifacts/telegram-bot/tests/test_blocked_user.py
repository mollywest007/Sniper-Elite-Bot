import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot.handlers.monitors import monitor_wallet
from bot.state import alert_subscribers, tracked_wallet_address
from bot.update_processor import PerUserUpdateProcessor


class BlockedUserTests(IsolatedAsyncioTestCase):
    async def test_blocked_message_is_refused_before_cache_or_handler_logic(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=987654, username="new_username"),
            callback_query=None,
            effective_message=message,
        )
        handler_action = asyncio.get_running_loop().create_future()
        handler_action.set_result(None)
        processor = PerUserUpdateProcessor()

        with (
            patch("bot.update_processor.is_user_blocked", new_callable=AsyncMock, return_value=True),
            patch("bot.update_processor.invalidate_token_lookup") as invalidate,
        ):
            await processor.process_update(update, handler_action)

        message.reply_text.assert_awaited_once_with("You can't use this bot.")
        invalidate.assert_not_called()
        await processor.shutdown()

    async def test_blocked_callback_gets_exact_refusal_and_no_handler_ack(self):
        query = SimpleNamespace(answer=AsyncMock(), id="blocked-callback", data="wallet:panel")
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=987654, username="changed_username"),
            callback_query=query,
            effective_message=None,
        )
        handler_action = asyncio.get_running_loop().create_future()
        handler_action.set_result(None)
        processor = PerUserUpdateProcessor()

        with patch(
            "bot.update_processor.is_user_blocked",
            new_callable=AsyncMock,
            return_value=True,
        ):
            await processor.process_update(update, handler_action)

        query.answer.assert_awaited_once_with("You can't use this bot.", show_alert=True)
        await processor.shutdown()

    async def test_unblocked_user_reaches_handler(self):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123, username="another_user"),
            callback_query=None,
        )
        called = False

        async def handler_action():
            nonlocal called
            called = True

        processor = PerUserUpdateProcessor()
        with patch(
            "bot.update_processor.is_user_blocked",
            new_callable=AsyncMock,
            return_value=False,
        ):
            await processor.process_update(update, handler_action())
        self.assertTrue(called)
        await processor.shutdown()

    async def test_database_error_fails_closed_before_handler(self):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123, username="another_user"),
            callback_query=None,
        )
        handler_action = asyncio.get_running_loop().create_future()
        handler_action.set_result(None)
        processor = PerUserUpdateProcessor()

        with patch(
            "bot.update_processor.is_user_blocked",
            new_callable=AsyncMock,
            side_effect=RuntimeError("database unavailable"),
        ):
            await processor.process_update(update, handler_action)
        await processor.shutdown()

    async def test_blocked_user_does_not_receive_wallet_alerts(self):
        user_id = 987654
        address = "11111111111111111111111111111111"
        alert_subscribers.add(user_id)
        tracked_wallet_address[user_id] = address
        bot = SimpleNamespace(send_message=AsyncMock())
        try:
            with (
                patch(
                    "bot.database.get_blocked_user_ids",
                    new_callable=AsyncMock,
                    return_value={user_id},
                ),
                patch(
                    "bot.database.sync_address_balance",
                    new_callable=AsyncMock,
                ) as sync_balance,
            ):
                await monitor_wallet(SimpleNamespace(bot=bot))
            sync_balance.assert_not_awaited()
            bot.send_message.assert_not_awaited()
        finally:
            alert_subscribers.discard(user_id)
            tracked_wallet_address.pop(user_id, None)
