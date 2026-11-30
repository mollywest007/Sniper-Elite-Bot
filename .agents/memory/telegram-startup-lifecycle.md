---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: start the Telegram bot automatically when the workspace starts or resumes, but do not publish or set up continuous 24/7 hosting unless explicitly asked. Use the managed Telegram Bot workflow with auto-start enabled as the single startup owner. Do not also launch the same lock-protected process from `.replit` `onBoot`; that hook does not necessarily run when an already-running workspace is merely reopened, and a second launcher can race the workflow. The old detached `setsid -f` boot path was observed to lose its child after the launching shell exited.

**Why:** Replit's documentation says `onBoot` executes when the environment boots or restarts, not necessarily each time an existing workspace is reopened. A managed workflow's auto-start setting is the supported workspace startup trigger; an unset workflow auto-start leaves the process stopped until a person or tool starts it.

**How to apply:** Preserve the existing bot and database. Enable auto-start on the existing Telegram Bot workflow, keep its Run button mapping, and use its workflow logs to verify startup. Do not claim a full close/reopen test unless the Replit workspace lifecycle was actually exercised.
