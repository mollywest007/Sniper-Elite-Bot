---
name: Smart stop-loss scope
description: User-approved execution and safety limits for the optional Smart Stop-Loss with Re-entry feature.
---

Use internal-ledger accounting only for Smart Stop-Loss and re-entry. Describe these events as “recorded” and label the stop-out price as a quote at close; do not imply that an on-chain swap occurred. Do not add long repeated warnings to these notifications. Re-entry safety uses fresh market quotes and liquidity only; cancel it if liquidity falls by 50% or more from the original buy. The bot does not currently have a rug/honeypot checker.

**Why:** the user approved concise, accurate ledger wording after confirming this feature has no on-chain swap path.

**How to apply:** use “recorded” labels in stop-out/re-entry notifications and keep the settings screen's quote/liquidity safety sentence. Do not add on-chain selling or claim rug protection without a separate request and new safety review.
