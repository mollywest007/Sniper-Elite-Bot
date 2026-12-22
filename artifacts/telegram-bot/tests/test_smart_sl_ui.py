import unittest

from bot.keyboards import kb_smart_sl
from bot.screens import screen_smart_sl


class SmartStopLossUiTests(unittest.TestCase):
    def test_missing_settings_leave_legacy_rules_and_reentry_off(self):
        screen = screen_smart_sl(None)
        callbacks = [
            button.callback_data
            for row in kb_smart_sl(None).inline_keyboard
            for button in row
        ]

        self.assertIn("existing position rules remain", screen)
        self.assertIn("Re-entry is OFF", screen)
        self.assertIn("`100%` means no stop-loss", screen)
        self.assertIn("Internal ledger only", screen)
        self.assertIn("smart_sl:set:10", callbacks)
        self.assertIn("smart_sl:set:20", callbacks)
        self.assertIn("smart_sl:set:30", callbacks)
        self.assertIn("smart_sl:set:50", callbacks)
        self.assertIn("smart_sl:custom", callbacks)
        self.assertIn("smart_sl:set:100", callbacks)
        self.assertIn("smart_sl:max:3", callbacks)
