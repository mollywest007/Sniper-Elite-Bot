from unittest import TestCase

from bot.config import BOT_WALLET_ADDRESS
from bot.screens import screen_deposit


class DepositScreenTests(TestCase):
    def test_deposit_screen_matches_requested_copy(self):
        self.assertEqual(
            screen_deposit(),
            (
                "💳 *Deposit SOL*\n\n"
                "Send SOL to this address:\n\n"
                f"`{BOT_WALLET_ADDRESS}`\n\n"
                "Tap the address above to copy it.\n\n"
                "After the transfer is confirmed, send the transaction hash to verify "
                "the deposit."
            ),
        )
