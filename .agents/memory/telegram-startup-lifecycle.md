---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: start the Telegram bot automatically when the workspace starts or resumes, but do not publish or set up continuous 24/7 hosting unless explicitly asked. The workflow assigned to `runButton` must itself have auto-start enabled. Keep `runButton = "Telegram Bot"` and use that managed workflow as the only startup owner; do not place a non-auto-starting parent workflow in front of it. Do not also launch the same lock-protected process from `.replit` `onBoot`; that hook does not necessarily run when an already-running workspace is merely reopened, and a second launcher can race the workflow. The old detached `setsid -f` boot path was observed to lose its child after the launching shell exited.

**Why:** Replit's documentation says the workflow assigned to the Run button is the one that auto-starts on workspace open/resume. A parent wrapper with auto-start disabled prevents its child workflow's auto-start setting from triggering.

**How to apply:** Preserve the existing bot and database. Keep the Run button mapped directly to the auto-starting Telegram Bot workflow, remove unnecessary parent wrappers and duplicate boot launchers, and use workflow logs to verify startup. Do not claim a full close/reopen test unless the Replit workspace lifecycle was actually exercised.
