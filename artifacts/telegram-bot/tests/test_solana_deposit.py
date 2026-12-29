from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot.solana import DepositVerificationUnavailable, fetch_deposit


SIGNATURE = "A" * 64
DESTINATION = "11111111111111111111111111111111"


def rpc_response(result):
    return SimpleNamespace(
        status_code=200,
        json=lambda: {"result": result},
    )


class SolanaDepositTests(IsolatedAsyncioTestCase):
    async def test_deposit_lookup_retries_once_and_returns_confirmed_amount(self):
        confirmed = {
            "transaction": {
                "signatures": [SIGNATURE],
                "message": {
                    "accountKeys": [{"pubkey": DESTINATION}],
                },
            },
            "meta": {
                "err": None,
                "preBalances": [100],
                "postBalances": [1_500_000_100],
            },
        }
        client = SimpleNamespace(
            post=AsyncMock(
                side_effect=[
                    rpc_response(None),
                    rpc_response(confirmed),
                ]
            )
        )

        with (
            patch("bot.solana._http_client", return_value=client),
            patch("bot.solana.asyncio.sleep", new_callable=AsyncMock),
        ):
            amount = await fetch_deposit(SIGNATURE, DESTINATION)

        self.assertEqual(amount, 1.5)
        self.assertEqual(client.post.await_count, 2)
        timeout = client.post.await_args.kwargs["timeout"]
        self.assertEqual(timeout.read, 8.0)
        self.assertEqual(timeout.connect, 3.0)

    async def test_unconfirmed_deposit_is_not_credited_as_verified(self):
        client = SimpleNamespace(
            post=AsyncMock(
                return_value=rpc_response(None),
            )
        )

        with (
            patch("bot.solana._http_client", return_value=client),
            patch("bot.solana.asyncio.sleep", new_callable=AsyncMock),
        ):
            amount = await fetch_deposit(SIGNATURE, DESTINATION)

        self.assertIsNone(amount)
        self.assertEqual(client.post.await_count, 3)

    async def test_rpc_timeouts_retry_then_succeed(self):
        confirmed = {
            "transaction": {
                "signatures": [SIGNATURE],
                "message": {
                    "accountKeys": [{"pubkey": DESTINATION}],
                },
            },
            "meta": {
                "err": None,
                "preBalances": [100],
                "postBalances": [1_000_000_100],
            },
        }
        client = SimpleNamespace(
            post=AsyncMock(
                side_effect=[
                    TimeoutError(),
                    rpc_response(confirmed),
                ]
            )
        )

        with (
            patch("bot.solana._http_client", return_value=client),
            patch("bot.solana.asyncio.sleep", new_callable=AsyncMock),
        ):
            amount = await fetch_deposit(SIGNATURE, DESTINATION)

        self.assertEqual(amount, 1.0)
        self.assertEqual(client.post.await_count, 2)

    async def test_rpc_failures_are_reported_as_unavailable_not_unverified(self):
        client = SimpleNamespace(
            post=AsyncMock(side_effect=TimeoutError()),
        )

        with (
            patch("bot.solana._http_client", return_value=client),
            patch("bot.solana.asyncio.sleep", new_callable=AsyncMock),
        ):
            with self.assertRaises(DepositVerificationUnavailable):
                await fetch_deposit(SIGNATURE, DESTINATION)

        self.assertEqual(client.post.await_count, 3)
