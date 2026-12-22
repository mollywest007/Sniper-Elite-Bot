---
name: Smart stop-loss scope
description: User-approved execution and safety limits for the optional Smart Stop-Loss with Re-entry feature.
---

Use internal-ledger accounting only for Smart Stop-Loss and re-entry. Do not imply that this feature performs an on-chain swap or accounts for actual chain fees or swap slippage. Re-entry safety uses fresh market quotes and liquidity only; cancel it if liquidity falls by 50% or more from the original buy. The bot does not currently have a rug/honeypot checker.

**Why:** the user selected internal-ledger-only sell behavior and quote/liquidity-only re-entry safety after being told the bot lacks an on-chain swap path and rug checks.

**How to apply:** disclose internal-ledger settlement in stop-out/re-entry execution notices, not in the Smart SL settings screen. The settings screen should end with the quote/liquidity safety sentence. Do not add on-chain selling or claim rug protection without a separate request and new safety review.
