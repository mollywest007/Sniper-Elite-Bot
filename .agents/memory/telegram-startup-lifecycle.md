---
name: Telegram startup lifecycle
description: User wants the Telegram bot to restart on workspace boot, not run 24/7.
---

The user's requested scope is workspace-only: start the Telegram bot when the workspace opens or resumes, but do not publish or set up continuous 24/7 hosting unless explicitly asked. Enable auto-start on the existing managed `Telegram Bot` workflow and keep `.replit`'s Run button mapped directly to that same workflow. Do not leave a `Project` wrapper in between: Replit only auto-starts the workflow selected by the Run button, not a child it invokes. A `.replit` `onBoot` hook runs only when the environment boots/restarts and is not a reliable substitute when a workspace is reopened without a full environment boot. The old detached `setsid -f` boot path was observed to lose its child after the launching shell exited.

**Why:** Replit's documentation says the workflow assigned to the Run button is the one that auto-starts on workspace open/resume. The auto-start flag is managed separately from `.replit`; a parent wrapper with auto-start disabled prevents a child from starting.

**How to apply:** Preserve the existing bot and database. Set the managed Telegram Bot workflow to auto-start, map `runButton` directly to it, and remove the generated Project wrapper after configuring the workflow. Confirm the exact workspace lifecycle separately; do not claim a full close/reopen test unless it was exercised.
