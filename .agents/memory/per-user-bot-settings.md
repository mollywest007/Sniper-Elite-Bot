---
name: Per-user bot settings
description: Scope Telegram settings and commands to each user's own preference row.
---

User-adjustable bot settings must be read and written by Telegram user ID. The legacy `settings` row is shared; use it only to seed a user's initial preference row and never update it from user commands or settings buttons. Account reset must include the user's preference row and leave the legacy global row alone.

**Why:** any user changing the shared row made other users see their settings change too; first-access defaults preserve the existing baseline while future edits stay isolated.

**How to apply:** route Settings and Security screens plus `/set` through user-scoped settings helpers. If a preference is intended to affect a trading path, verify that consumer explicitly instead of assuming the settings page already controls it.
