---
name: Telegram startup lifecycle
description: The user wants the bot to start on workspace environment boot, not run 24/7.
---

The user explicitly wants workspace-scoped startup and does not want 24/7 hosting. Use `.replit` `onBoot` to launch the single local polling process when the workspace environment boots. Do not set up a VM deployment or a competing poller. Keep the token in workspace Secrets and never expose it. Reopening a suspended environment may not generate a new boot event; do not claim that case is verified without a real resume test.

**Why:** The user corrected the scope: they want the bot active when they reopen the workspace, and do not want continuous hosting. The `onBoot` hook is the documented environment-start trigger, while a deployment would run independently of the workspace.

**How to apply:** Keep `.replit`'s `onBoot` command pointed at `bash scripts/start-telegram-bot.sh --background`. Check the startup log for successful token validation and Telegram initialization. Explain that boot-triggered startup and resuming an already-running suspended environment are distinct platform events.
