---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: when the Replit environment boots after reopening the project, launch the Telegram bot automatically. Do not publish or set up continuous 24/7 hosting unless explicitly asked. Keep the `.replit` workspace boot hook configured to call the existing launcher with its background/supervised mode; keep the Run button pointed at the managed Telegram Bot workflow.

**Why:** The user explicitly rejected always-on hosting and wants the prior workspace-reopen behavior restored.

**How to apply:** Preserve the existing bot and database. Validate the exact `onBoot` command and secret availability; do not claim a full close/reopen test unless the Replit workspace lifecycle was actually exercised.
