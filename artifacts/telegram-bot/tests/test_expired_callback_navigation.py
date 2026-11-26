from unittest import TestCase

from bot.handlers.callbacks import _can_process_after_expired_ack


class ExpiredCallbackNavigationTests(TestCase):
    def test_safe_navigation_can_still_render_after_acknowledgement_expires(self):
        for callback_data in (
            "wallet:panel",
            "wallet:refresh",
            "menu:home",
            "portfolio",
            "sniper:panel",
            "wins:show:12",
        ):
            with self.subTest(callback_data=callback_data):
                self.assertTrue(_can_process_after_expired_ack(callback_data))

    def test_trade_and_funds_actions_are_not_replayed_after_expiry(self):
        for callback_data in (
            "sniper:buy:token",
            "withdraw:confirm",
            "portfolio:close:123",
            "sniper:toggle:autoBuy",
        ):
            with self.subTest(callback_data=callback_data):
                self.assertFalse(_can_process_after_expired_ack(callback_data))
