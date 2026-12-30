# Phase Snipe Telegram Bot

Phase Snipe is a Telegram-only Solana sniper bot. Users manage wallets, configure
sniping, inspect token markets, and execute trades through Telegram inline menus
and commands. There is no website or browser dashboard.

## Run & Operate

- The Telegram bot is intended to run in a single always-on Replit VM deployment.
- The workspace Run workflow is intentionally non-polling; do not start a second
  bot with the same Telegram token, because Telegram permits one long-polling
  consumer per token.
- Do not add an `.replit` `onBoot` bot launcher alongside the VM deployment.
- The bot reads `BOT_TOKEN` first and falls back to the existing
  `TELEGRAM_BOT_TOKEN` secret. Keep credentials in Replit Secrets, never source.
- It retries missing token availability 20 times, three seconds apart, without
  logging the token value.
- Startup requires `DATABASE_URL`, pins Python 3.11, verifies the Telegram
  account, clears any webhook without dropping queued updates, and starts long polling.
- Workspace secrets: `BOT_TOKEN` (preferred) or existing `TELEGRAM_BOT_TOKEN`.
  The bot does not require production secrets.
- Optional environment variables: `BOT_WALLET_ADDRESS`, `BOT_WALLET_PRIVATE_KEY`,
  `BOT_ADMIN_TELEGRAM_ID` (numeric Telegram user ID), `COOLDOWN_MS`

## Stack

- Python 3.11
- `python-telegram-bot` 21.3 with async job queue
- PostgreSQL via `asyncpg`
- Solana JSON-RPC, Jupiter, Dexscreener, and Pump.fun HTTP integrations

## Where things live

- `artifacts/telegram-bot/main.py` — Telegram polling entry point
- `artifacts/telegram-bot/bot/handlers/commands.py` — slash commands
- `artifacts/telegram-bot/bot/handlers/callbacks.py` — inline-button actions
- `artifacts/telegram-bot/bot/handlers/messages.py` — token-address and settings input
- `artifacts/telegram-bot/bot/handlers/monitors.py` — wallet and market monitors
- `artifacts/telegram-bot/bot/database.py` — async database access
- `artifacts/telegram-bot/bot/keyboards.py` — Telegram inline keyboards
- `artifacts/telegram-bot/bot/screens.py` — Telegram message content
- `lib/db/src/schema/index.ts` — database schema

## Telegram commands

- `/start` — open the main sniper menu
- `/menu` — return to the main menu
- `/wallet` — view and manage the wallet
- `/set` — configure buy amount, slippage, or priority fee
- `/help` — show help and support information
- `/resetuser <username or Telegram ID>` — owner-only reset with confirmation
- `/setmin <username or Telegram ID> <amount>` — owner-only custom snipe minimum in SOL
- `/clearmin <username or Telegram ID>` — owner-only custom-minimum removal
- `/listmin` — owner-only list of custom snipe minimums
- `/block <username or Telegram ID> [reason]` — owner-only access block with confirmation
- `/unblock <username or Telegram ID>` — owner-only unblock with confirmation
- `/blocked` — owner-only list of blocked users
- `/smartsl_stats` — owner-only smart stop-loss recovery and drop counts

Users can open **Sniper → Edit Config → Smart SL & Re-entry** to choose a
stop-loss percent, enable re-entry, and set a limit of one to three re-entries.
This feature is opt-in; users without a saved setting retain their current
position TP/SL behavior. Re-entry uses the bot's internal ledger and fresh
market quotes, not on-chain swaps.

## Setup

After a fresh import:

1. Install the workspace dependencies with `pnpm install`.
2. Apply the PostgreSQL schema with `pnpm --filter @workspace/db run push`.
3. Replit's PostgreSQL database provides `DATABASE_URL` automatically. Add
   `TELEGRAM_BOT_TOKEN` as a Replit Secret. The optional
    `BOT_ADMIN_TELEGRAM_ID` must be a numeric Telegram user ID. The startup
    launcher installs/resolves the Python dependencies through `uv`.
4. Publish with the **VM** deployment target and run command
   `bash scripts/start-telegram-bot.sh`. `TELEGRAM_BOT_TOKEN` is already present
   in production Secrets; workspace Secrets do not automatically carry over.
5. Do not run the workspace poller while the VM deployment is active.
6. Send `/start` to the bot in Telegram.

## Railway preparation

- Railway start command: `bash scripts/start-telegram-bot-railway.sh`
- Required variable names: `BOT_TOKEN` or `TELEGRAM_BOT_TOKEN`, `DATABASE_URL`,
  `PORT`. The Railway launcher sets its internal `RAILWAY_RUNTIME` marker.
- Optional variable names: `BOT_WALLET_ADDRESS`, `BOT_WALLET_PRIVATE_KEY`,
  `BOT_ADMIN_TELEGRAM_ID`, `COOLDOWN_MS`.
- Railway startup validates that the migrated tables exist; it does not run
  `seed()`, create/alter tables, or rewrite the wallet row.
- To copy production data one time into a new empty Railway database, run
  `python scripts/migrate-production-to-railway.py` from the repository root.
  It asks for both database URLs with hidden prompts, prints no URLs, rejects a
  non-empty target, shows source counts, and requires typing `COPY` before it
  starts. It streams a read-only source snapshot through `pg_dump` into a
  single-transaction `pg_restore`, then compares target counts. Do not run it
  against a target that already contains data.
- The Replit deployment continues to use
  `bash scripts/start-telegram-bot.sh`.

## Architecture decisions

- Telegram is the only user interface; web frontend and API workflows are not
  part of the runtime.
- The bot uses async polling and an asyncpg connection pool for responsive
  Telegram interactions. In production, the VM is the sole polling process.
- Solana market and chain access stays in the bot so Telegram actions do not
  require a separate web server.