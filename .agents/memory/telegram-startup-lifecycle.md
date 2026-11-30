---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: start the Telegram bot when the Replit environment boots after the workspace is reopened, but do not publish or set up continuous 24/7 hosting unless explicitly asked. The configured Run button may be a reserved `Project` wrapper that the workflow manager cannot directly configure for auto-start; auto-start on its child is not enough. Keep `.replit` `onBoot` pointed at `bash scripts/start-telegram-bot.sh --supervised` as the workspace-boot trigger, and keep the managed Telegram Bot workflow's auto-start disabled to avoid two startup owners. The old detached `setsid -f` boot path was observed to lose its child after the launching shell exited.

**Why:** Replit's documentation says auto-start applies to the workflow assigned to the Run button, and `.replit` has no `autoStart` property. The workflow tool may regenerate the reserved `Project` wrapper, leaving a child workflow auto-start setting unable to start the parent.

**How to apply:** Preserve the existing bot and database. Use the supervised `onBoot` command for workspace environment boot, retain the Telegram workflow for manual Run, and rely on its shared process lock to prevent a duplicate. Do not claim a full close/reopen test unless the Replit workspace lifecycle was actually exercised.
