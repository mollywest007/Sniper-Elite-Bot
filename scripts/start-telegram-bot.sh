#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
LOCK_FILE="${TMPDIR:-/tmp}/phase-snipe-telegram-bot.lock"
LOG_FILE="${TMPDIR:-/tmp}/phase-snipe-telegram-bot.log"

if [[ "${1:-}" == "--background" ]]; then
  nohup bash "$SCRIPT_DIR/$(basename -- "${BASH_SOURCE[0]}")" \
    >>"$LOG_FILE" 2>&1 </dev/null &
  exit 0
fi

cd "$ROOT_DIR/artifacts/telegram-bot"
flock -n -E 99 "$LOCK_FILE" uv run --project "$ROOT_DIR" --locked python main.py
status=$?

if [[ $status -eq 99 ]]; then
  echo "Telegram bot is already running."
  exit 0
fi

exit "$status"
