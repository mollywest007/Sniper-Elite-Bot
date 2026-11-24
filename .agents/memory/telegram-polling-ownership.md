---
name: Telegram polling ownership
description: Operational constraint for the project's Python and legacy TypeScript Telegram runtimes.
---

This project is a Telegram bot only; do not build or add a website unless the user explicitly asks. Only one Telegram bot runtime may poll with the configured token. The Python bot is the intended runtime; an older TypeScript/grammY process can still consume updates and create inconsistent portfolio behavior.

**Why:** The user explicitly wants a Telegram bot, not a website. Telegram allows only one active `getUpdates` consumer per bot token. Polling conflicts have come from both stale legacy processes and an older local Python process left alive after a workflow restart; a stale runtime also handled trades through a legacy path that deducted funds without creating an open position. `python-telegram-bot` closes its event loop when `run_polling()` exits, so reusing that loop after a network failure causes later retry attempts to fail with `RuntimeError: Event loop is closed`. Replit workspace workflows do not automatically start just because the workspace opens; `runButton` selects which command runs when the user starts it.

**How to apply:** On a polling conflict, check for multiple local bot process trees and stale bot runtimes before assuming the token or handler code is broken. Stop only the stale process and confirm one remains. Keep the Telegram bot as the direct Run button target, and do not promise that opening the workspace alone will start it. Retry transient Telegram API network failures during startup with bounded backoff, and create a fresh asyncio event loop on every `run_polling()` retry because the previous attempt closes its loop.