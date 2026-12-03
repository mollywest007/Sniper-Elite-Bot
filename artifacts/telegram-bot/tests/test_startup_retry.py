import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from telegram import Update
from telegram.error import NetworkError

import main


class FakeApplication:
    def __init__(self, error=None):
        self.error = error
        self.run_polling_calls = []
        self.loop = None

    def run_polling(self, **kwargs):
        self.loop = asyncio.get_event_loop()
        self.run_polling_calls.append(kwargs)
        if self.error:
            raise self.error


class StartupRetryTests(unittest.TestCase):
    def test_transient_telegram_network_error_retries_without_dropping_updates(self):
        failed_app = FakeApplication(NetworkError("Bad Gateway"))
        recovered_app = FakeApplication()

        with (
            patch("main.load_telegram_bot_token", return_value="test-token"),
            patch(
                "main.build_application",
                side_effect=[failed_app, recovered_app],
            ),
            patch("main.time.sleep") as sleep,
        ):
            main.main()

        sleep.assert_has_calls([call(2)])
        self.assertEqual(len(failed_app.run_polling_calls), 1)
        self.assertEqual(len(recovered_app.run_polling_calls), 1)
        self.assertIsNot(failed_app.loop, recovered_app.loop)
        self.assertTrue(failed_app.loop.is_closed())
        self.assertEqual(
            recovered_app.run_polling_calls[0]["allowed_updates"],
            Update.ALL_TYPES,
        )
        self.assertFalse(recovered_app.run_polling_calls[0]["drop_pending_updates"])
        self.assertFalse(recovered_app.run_polling_calls[0]["close_loop"])


class NetworkErrorLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def test_polling_network_errors_are_rate_limited_without_tracebacks(self):
        error = NetworkError("Bad Gateway")
        with (
            patch.object(main, "_last_network_error_log_at", 0.0),
            patch.object(main.time, "monotonic", return_value=1000.0),
            patch.object(main.logger, "warning") as warning,
            patch.object(main.logger, "error") as error_log,
        ):
            await main.on_error(None, SimpleNamespace(error=error))
            await main.on_error(None, SimpleNamespace(error=error))

        warning.assert_called_once()
        error_log.assert_not_called()


class TelegramStartupConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_clears_webhook_then_verifies_identity_without_dropping_updates(self):
        bot = SimpleNamespace(
            get_me=AsyncMock(
                return_value=SimpleNamespace(username="phase_snipe", id=123)
            ),
            delete_webhook=AsyncMock(),
        )

        events = []
        bot.delete_webhook.side_effect = lambda **kwargs: events.append("delete_webhook")
        bot.get_me.side_effect = lambda: events.append("get_me") or SimpleNamespace(
            username="phase_snipe",
            id=123,
        )
        await main.prepare_telegram_polling(bot)

        bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False)
        bot.get_me.assert_awaited_once_with()
        self.assertEqual(events, ["delete_webhook", "get_me"])


class MissingTokenRetryTests(unittest.TestCase):
    def test_missing_token_retries_twenty_times_and_never_logs_a_secret(self):
        with (
            patch("main.read_telegram_bot_token", return_value=""),
            patch("main.time.sleep") as sleep,
            patch("main.logger.error") as error_log,
        ):
            with self.assertRaises(main.MissingTelegramBotTokenError):
                main.load_telegram_bot_token()

        self.assertEqual(error_log.call_count, 20)
        self.assertEqual(sleep.call_args_list, [call(3)] * 19)

    def test_bot_token_name_is_preferred_with_legacy_secret_fallback(self):
        with patch.dict(
            os.environ,
            {
                "BOT_TOKEN": "deployment-test-token",
                "TELEGRAM_BOT_TOKEN": "workspace-test-token",
            },
            clear=True,
        ):
            self.assertEqual(
                main.read_telegram_bot_token(),
                "deployment-test-token",
            )

        with patch.dict(
            os.environ,
            {"TELEGRAM_BOT_TOKEN": "workspace-test-token"},
            clear=True,
        ):
            self.assertEqual(
                main.read_telegram_bot_token(),
                "workspace-test-token",
            )
