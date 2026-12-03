# Phase Snipe Telegram Bot

Phase Snipe is a Telegram-only Solana sniper bot. Users manage wallets, configure
sniping, inspect token markets, and execute trades through Telegram inline menus
and commands. There is no website or browser dashboard.

## Run & Operate

- The 24/7 runtime is a Reserved VM deployment using
  `bash scripts/start-telegram-bot.sh`.
- The workspace has no bot workflow or boot hook. Do not start a second local
  poller while the VM deployment is active.
- The bot reads `BOT_TOKEN` first and falls back to the existing
  `TELEGRAM_BOT_TOKEN` secret. Keep credentials in Replit Secrets, never source.
- Startup requires `DATABASE_URL`, pins Python 3.11, verifies the Telegram
  account, clears any webhook without dropping queued updates, and starts long polling.
- Production requires `BOT_TOKEN` in Publishing > Adjust settings >
  Production app secrets. Production has a separate database from development;
  copy development data during publishing to preserve current bot users/settings.
- After changing Python bot code: republish the VM deployment.
- Workspace secret: `TELEGRAM_BOT_TOKEN`; deployment secret: `BOT_TOKEN`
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

## Setup

After a fresh import:

1. Install the workspace dependencies with `pnpm install`.
2. Apply the PostgreSQL schema with `pnpm --filter @workspace/db run push`.
3. Replit's PostgreSQL database provides `DATABASE_URL` automatically. Add
   `TELEGRAM_BOT_TOKEN` as a Replit Secret. The optional
   `BOT_ADMIN_TELEGRAM_ID` must be a numeric Telegram user ID. The Telegram Bot
   workflow installs the Python dependencies through `uv` automatically.
4. The workspace boot hook starts the bot automatically. Use the
   **Telegram Bot** workflow to start or inspect it manually.
5. Send `/start` to the bot in Telegram.

## Architecture decisions

- Telegram is the only user interface; web frontend and API workflows are not
  part of the runtime.
- The bot uses async polling and an asyncpg connection pool for responsive
  Telegram interactions.
- Solana market and chain access stays in the bot so Telegram actions do not
  require a separate web server.