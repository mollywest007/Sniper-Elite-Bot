---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: when the Replit environment boots after reopening the project, launch the Telegram bot automatically. Do not publish or set up continuous 24/7 hosting unless explicitly asked. Keep the `.replit` workspace boot hook pointed at the existing launcher in foreground supervised mode; keep the Run button pointed at the managed Telegram Bot workflow. The old detached `setsid -f` boot path was observed to lose its child after the launching shell exited, so do not reintroduce that path for workspace startup.

**Why:** The user explicitly rejected always-on hosting and wants the prior workspace-reopen behavior restored. A detached launcher child disappeared after its shell command completed in a workspace startup simulation; foreground supervision keeps the bot attached to the lifecycle that owns it.

**How to apply:** Preserve the existing bot and database. Validate the exact `onBoot` command and secret availability; do not claim a full close/reopen test unless the Replit workspace lifecycle was actually exercised.
