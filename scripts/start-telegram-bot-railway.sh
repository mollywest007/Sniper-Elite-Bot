#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
BOT_DIR="$ROOT_DIR/artifacts/telegram-bot"

if [[ -z "${BOT_TOKEN:-}" && -z "${TELEGRAM_BOT_TOKEN:-}" ]]; then
  echo "Startup failed: set BOT_TOKEN or TELEGRAM_BOT_TOKEN in Railway variables." >&2
  exit 78
fi
if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "Startup failed: set DATABASE_URL in Railway variables." >&2
  exit 78
fi
if [[ -z "${PORT:-}" ]]; then
  echo "Startup failed: Railway must provide PORT for the readiness endpoint." >&2
  exit 78
fi

export RAILWAY_RUNTIME=1
cd "$BOT_DIR"
exec python main.py
