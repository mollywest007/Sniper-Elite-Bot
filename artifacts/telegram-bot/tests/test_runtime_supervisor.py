from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import main


class RuntimeSupervisorTests(TestCase):
    def test_unexpected_startup_error_retries_and_clean_stop_exits(self):
        app = SimpleNamespace(run_polling=Mock())

        with (
            patch("main.load_telegram_bot_token", return_value="test-token"),
            patch(
                "main.build_application",
                side_effect=[RuntimeError("temporary startup failure"), app],
            ) as build_application,
            patch("main.time.sleep") as sleep,
            patch("main.logger") as logger,
        ):
            main.main()

        self.assertEqual(build_application.call_count, 2)
        sleep.assert_called_once_with(2)
        app.run_polling.assert_called_once()
        logger.exception.assert_called_once()
