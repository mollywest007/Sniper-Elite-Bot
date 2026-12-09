import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from telegram import Update
from telegram.error import Conflict, NetworkError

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
        self.assertEqual(recovered_app.run_polling_calls[0]["bootstrap_retries"], 0)

    def test_conflict_retries_with_five_second_initial_backoff(self):
        failed_app = FakeApplication(Conflict("terminated by other getUpdates request"))
        recovered_app = FakeApplication()

        with (
            patch("main.load_telegram_bot_token", return_value="test-token"),
            patch(
                "main.build_application",
                side_effect=[failed_app, recovered_app],
            ),
            patch("main.time.sleep") as sleep,
            patch.object(main, "_conflict_started_at", None),
            patch.object(main, "_conflict_retry_number", 0),
        ):
            main.main()

        sleep.assert_called_once_with(5)
        self.assertEqual(len(failed_app.run_polling_calls), 1)
        self.assertEqual(len(recovered_app.run_polling_calls), 1)

    def test_conflict_exits_after_ten_minutes_without_traceback_loop(self):
        failed_app = FakeApplication(
            Conflict("terminated by other getUpdates request")
        )
        clock = [100.0]

        def advance(seconds):
            clock[0] += seconds

        with (
            patch("main.load_telegram_bot_token", return_value="test-token"),
            patch("main.build_application", return_value=failed_app),
            patch("main.time.monotonic", side_effect=lambda: clock[0]),
            patch("main.time.sleep", side_effect=advance) as sleep,
            patch.object(main, "_conflict_started_at", None),
            patch.object(main, "_conflict_retry_number", 0),
            patch.object(main.logger, "critical") as critical,
        ):
            with self.assertRaises(SystemExit) as exit_error:
                main.main()

        self.assertEqual(exit_error.exception.code, 75)
        self.assertEqual(sum(call.args[0] for call in sleep.call_args_list), 600)
        critical.assert_called_once()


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

    async def test_conflict_error_handler_stops_polling_cleanly(self):
        error = Conflict("terminated by other getUpdates request")
        application = SimpleNamespace(running=True, stop_running=Mock())
        context = SimpleNamespace(error=error, application=application)

        with (
            patch.object(main, "_conflict_started_at", None),
            patch.object(main.logger, "warning") as warning,
            patch.object(main.logger, "error") as error_log,
        ):
            await main.on_error(None, context)

        application.stop_running.assert_called_once_with()
        warning.assert_called_once_with("Another instance is polling, waiting")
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


class ReadinessServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await main.close_readiness_server()

    async def asyncTearDown(self):
        await main.close_readiness_server()

    async def _request(self, port, target):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(
            f"GET {target} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode()
        )
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), timeout=2)
        writer.close()
        await writer.wait_closed()
        return response

    async def test_root_returns_http_200_and_unknown_path_returns_404(self):
        server = await main.start_readiness_server(port=0)
        self.assertIsNotNone(server)
        port = server.sockets[0].getsockname()[1]

        root_response = await self._request(port, "/")
        missing_response = await self._request(port, "/missing")

        self.assertTrue(root_response.startswith(b"HTTP/1.1 200 OK"))
        self.assertTrue(root_response.endswith(b"OK\n"))
        self.assertTrue(missing_response.startswith(b"HTTP/1.1 404 Not Found"))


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
