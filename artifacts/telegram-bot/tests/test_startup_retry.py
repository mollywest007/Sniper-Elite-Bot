import unittest
from unittest.mock import call, patch

from telegram import Update
from telegram.error import NetworkError

import main


class FakeApplication:
    def __init__(self, error=None):
        self.error = error
        self.run_polling_calls = []

    def run_polling(self, **kwargs):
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
        self.assertEqual(
            recovered_app.run_polling_calls[0]["allowed_updates"],
            Update.ALL_TYPES,
        )
        self.assertFalse(recovered_app.run_polling_calls[0]["drop_pending_updates"])
