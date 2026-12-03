---
name: Telegram startup lifecycle
description: User now requires the Telegram bot to stay online 24/7 on a VM deployment.
---

The user explicitly changed the requirement to a 24/7 Telegram bot. Use a Reserved VM deployment as the sole poller, not Autoscale or Static. Remove the workspace workflow and boot hook so a second process cannot poll the same token. Production app secrets are configured separately in Publishing settings; do not copy or expose token values. Replit's production database is separate from development, and the user chose to copy development data when publishing.

**Why:** The user explicitly asked for 24/7 hosting in the latest request, superseding the earlier workspace-only scope. The bot's early `onBoot` ran before Secrets were available, while VM deployments receive production secrets and keep a long-polling process alive.

**How to apply:** Use the VM run command `bash scripts/start-telegram-bot.sh` and set `BOT_TOKEN` in Production app secrets. Keep the local poller removed. Copy development data during publishing; do not claim 24/7 operation until the user publishes and deployment logs confirm it.
