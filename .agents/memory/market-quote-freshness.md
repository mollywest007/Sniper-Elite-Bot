---
name: Market quote freshness boundaries
description: Performance contract for cached portfolio views and trading quotes in the Telegram bot.
---

Portfolio and wallet summary screens may use the latest stored market valuation, refreshed by the background position monitor every 15 seconds. Token-search cards may reuse a live quote for a few seconds. Buys, manual closes, explicit trade refreshes, and automatic TP/SL checks must bypass this cache and fetch a fresh quote. Show progress immediately for network-bound lookups, parallelize independent balance/price checks, and keep deposit verification bounded without crediting unconfirmed transactions. Keep the Telegram Bot API connection pool large enough for the configured concurrent update count, with a separate pool for long polling.

**Why:** Re-fetching every token quote on each screen navigation made the bot feel slow; reusing recent display data improves responsiveness without basing trades or TP/SL decisions on cached prices. The user has repeatedly asked for a fast, smooth bot, but deposit and trade safety checks must remain strict. The default Telegram HTTP pool held one connection while the bot allowed multiple concurrent updates, which queued API calls.

**How to apply:** When changing quote caching or valuation screens, keep cached data limited to display flows and retain forced refreshes for any action that changes a position or checks its TP/SL threshold. For slow network operations, send a short progress state first and use explicit time bounds rather than long retry loops.
