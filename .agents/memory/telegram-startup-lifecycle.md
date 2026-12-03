---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: do not set up continuous 24/7 hosting unless explicitly asked. The managed Telegram Bot workflow receives Secrets after the environment is provisioned, but Replit's `onBoot` runs before Secrets are injected; logs confirmed it can execute and still fail because `TELEGRAM_BOT_TOKEN` is absent. Replit workflows do not automatically run merely because the editor opens, and workflow `autoStart` only starts immediately after configuration rather than on each workspace open. Therefore project configuration alone cannot securely make this secret-dependent bot auto-start on editor open; this needs Replit to provide a post-secret workspace-start trigger, or the user must start the workflow manually (or choose a deployment, which they have declined). The old detached `setsid -f` boot path was also observed to lose its child after the launching shell exited.

**Why:** Replit's documented lifecycle and actual startup logs show the boot hook runs before Secrets are available, while workflows require the post-provisioned environment and do not auto-run on editor open.

**How to apply:** Preserve the bot, database, and single-process lock. Do not claim `onBoot` can start a secret-dependent bot or that editor open starts a workflow. Verify with fresh logs; unless Replit exposes a post-secret auto-start trigger, explain the platform boundary rather than adding another failing launcher.
