---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: start the Telegram bot when the Replit environment boots after the workspace is reopened, but do not publish or set up continuous 24/7 hosting unless explicitly asked. Use `.replit` `onBoot = "bash scripts/start-telegram-bot.sh --supervised"` as the persistent workspace-environment boot hook; keep the managed Telegram Bot workflow mapped directly to the Run button for manual starts. The workflow tool's `autoStart` parameter starts a workflow immediately after configuration but is not itself a persistent workspace-open trigger. A boot hook only runs when the environment actually boots or resumes; closing an editor tab while the environment remains active does not trigger it. The old detached `setsid -f` boot path was observed to lose its child after the launching shell exited.

**Why:** The workflow configuration API's `autoStart` means start after configuration, not start every time the workspace opens. Replit's docs do not guarantee workflows auto-run merely because the editor opens; the environment boot hook is the supported project-level trigger when the environment starts.

**How to apply:** Preserve the existing bot and database. Keep the supervised `onBoot` hook and a single process lock. Verify its exact command and initialization logs, but do not claim a full close/reopen test unless the Replit environment was actually stopped/suspended and reopened.
