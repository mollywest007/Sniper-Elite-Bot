import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import call, patch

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
