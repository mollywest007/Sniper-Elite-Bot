---
name: Telegram startup lifecycle
description: Replit workspace boot hooks, managed workflows, and always-on hosting for this bot.
---

Use the managed Telegram Bot workflow for interactive workspace sessions and a published VM deployment for continuous operation independent of the workspace. Do not rely on `onBoot` to host a long-running bot: it is intended for short environment setup actions, and detached child processes may not survive after the hook exits.

**Why:** The bot launcher can pass startup checks and initialize successfully when run by the managed workflow, while a detached child launched from a short-lived command can disappear as its parent execution ends.

**How to apply:** For workspace use, start the configured Telegram Bot workflow. For operation without opening the workspace or pressing Run, publish the existing VM deployment configuration.
