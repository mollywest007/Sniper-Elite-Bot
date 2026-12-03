---
name: Telegram startup lifecycle
description: The user wants workspace-only execution and does not want early hooks or 24/7 hosting.
---

The user explicitly wants workspace-only execution, no `onBoot` hook, and no 24/7 hosting. Use one Telegram Bot workflow invoking the foreground launcher; keep the token in workspace Secrets and never expose it. Do not claim that merely opening the editor starts the workflow: Replit's supported Run workflow requires Run to be invoked, and there is no persistent auto-start-on-editor-open setting.

**Why:** The user specifically rejected the early boot hook because it previously missed the token, and does not want a deployment. Replit's workflow `autoStart` API starts a workflow after configuration but is not a persistent workspace-open trigger.

**How to apply:** Configure only the `Telegram Bot` workflow with `bash scripts/start-telegram-bot.sh`, which receives workspace Secrets and is guarded by a single-process lock. Explain the Run-button limitation rather than promising editor-open auto-start.
