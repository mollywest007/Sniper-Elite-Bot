---
name: Telegram polling ownership
description: Operational constraint for the project's Python and legacy TypeScript Telegram runtimes.
---

This project is a Telegram bot only; do not build or add a website unless the user explicitly asks. Only one Telegram bot runtime may poll with the configured token. The Python bot is the intended runtime; an older TypeScript/grammY deployment can still consume updates and create inconsistent portfolio behavior. The app is configured for a Reserved VM, but it must be published for continuous operation after the workspace closes; do not run the development workflow and VM deployment against the same token at the same time.

**Why:** The user explicitly wants a Telegram bot, not a website. Telegram allows only one active `getUpdates` consumer per bot token. Polling conflicts have come from both stale legacy deployments and an older local Python process left alive after a workflow restart; a stale runtime also handled trades through a legacy path that deducted funds without creating an open position. Reserved VM publishing is required for this bot to keep running while the workspace is closed.

**How to apply:** On a polling conflict, check the local process list for multiple bot process trees before assuming a remote deployment. Stop only the stale process and confirm one remains. Before switching to the published VM, stop the development workflow so only the VM polls; if no local duplicate remains, find the legacy deployment, and rotate the token only if it cannot be stopped. Retry transient Telegram API network failures during startup with bounded backoff so a temporary 502 does not leave the bot offline.