---
name: Telegram bot profile description
description: Persistent user requirement for the bot's Telegram profile description.
---

Set the Telegram bot's short About text to "Best way to trade on Solana. Copy trade any wallet & trade faster + easier than anyone else!" Set its long profile description to:

The best onchain tools. Your edge in
the arena. Buy, sell and snipe instantly. Exclusive realtime data and
automation

Do not clear or replace either during startup.

**Why:** The user updated the exact profile wording after the previous startup constants kept restoring the old description.

**How to apply:** Set `set_my_short_description` to the About text and `set_my_description` to the long description whenever bot profile metadata is updated. Run metadata updates in the background so a slow Telegram configuration call does not delay polling.
