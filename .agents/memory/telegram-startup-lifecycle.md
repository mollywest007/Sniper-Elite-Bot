---
name: Telegram startup lifecycle
description: User now requires the Telegram bot to stay online 24/7 on a VM deployment.
---

The user explicitly changed the requirement to a 24/7 Telegram bot. Use a Reserved VM deployment as the sole production poller, not Autoscale or Static. Keep the local Telegram Bot workflow only for testing before deployment; stop/remove it before the VM begins polling so the same token is not used by two processes. Production app secrets are configured separately in Publishing settings; do not copy or expose token values. Replit's production database is separate from development, so deployment setup must account for whether existing bot data should be copied.

**Why:** The user explicitly asked for 24/7 hosting in the latest request, superseding the earlier workspace-only scope. The bot's early `onBoot` ran before Secrets were available, while VM deployments receive production secrets and keep a long-polling process alive.

**How to apply:** Use the VM run command `bash scripts/start-telegram-bot.sh`, set `BOT_TOKEN` in Production app secrets, and avoid starting the local workflow alongside the VM. Confirm production database setup before publishing; do not claim 24/7 operation until the user publishes and deployment logs confirm it.
