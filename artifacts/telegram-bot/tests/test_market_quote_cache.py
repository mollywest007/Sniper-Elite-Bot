from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot import market


def make_pair(price_native: str) -> dict:
    return {
        "chainId": "solana",
        "baseToken": {"address": "TokenAddress", "symbol": "TEST", "name": "Test"},
        "quoteToken": {"symbol": "SOL"},
        "priceNative": price_native,
        "priceUsd": "20",
    }


class MarketQuoteCacheTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.previous_cache = market._token_market_cache.copy()
        market._token_market_cache.clear()

    async def asyncTearDown(self):
        market._token_market_cache.clear()
        market._token_market_cache.update(self.previous_cache)

    async def test_repeat_lookup_uses_brief_cache_but_force_refresh_is_live(self):
        with (
            patch("bot.market._http_client", return_value=object()),
            patch(
                "bot.market._fetch_best_pair",
                new_callable=AsyncMock,
                side_effect=[make_pair("0.1"), make_pair("0.2")],
            ) as fetch_pair,
        ):
            first = await market.fetch_token_market("TokenAddress")
            cached = await market.fetch_token_market("TokenAddress")
            fresh = await market.fetch_token_market(
                "TokenAddress",
                force_refresh=True,
            )

        self.assertEqual(fetch_pair.await_count, 2)
        self.assertEqual(first["price_sol"], 0.1)
        self.assertEqual(cached["price_sol"], 0.1)
        self.assertEqual(fresh["price_sol"], 0.2)
