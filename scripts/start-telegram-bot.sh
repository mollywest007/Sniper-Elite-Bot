#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
SCRIPT_PATH="$SCRIPT_DIR/$(basename -- "${BASH_SOURCE[0]}")"
LOCK_FILE="${TMPDIR:-/tmp}/phase-snipe-telegram-bot.lock"
LOG_FILE="${TMPDIR:-/tmp}/phase-snipe-telegram-bot.log"
UV_BIN="$(command -v uv 2>/dev/null || true)"
PYTHON_BIN="$ROOT_DIR/.pythonlibs/bin/python"
SETSID_BIN="$(command -v setsid 2>/dev/null || true)"

if [[ -z "$UV_BIN" ]]; then
  for candidate in /nix/store/*-uv-*/bin/uv; do
    if [[ -x "$candidate" ]]; then
      UV_BIN="$candidate"
      break
    fi
  done
fi

if [[ "${1:-}" == "--background" ]]; then
  if [[ -z "$SETSID_BIN" && -x /usr/bin/setsid ]]; then
    SETSID_BIN="/usr/bin/setsid"
  fi
  if [[ -z "$SETSID_BIN" ]]; then
    echo "Could not find setsid to detach the Telegram bot from the boot command." >&2
    exit 127
  fi
  "$SETSID_BIN" -f bash "$SCRIPT_PATH" >>"$LOG_FILE" 2>&1 </dev/null
  exit 0
fi

if [[ -z "$UV_BIN" ]]; then
  echo "Could not find uv in the workspace PATH or Nix store." >&2
  exit 127
fi

export PATH="$ROOT_DIR/.pythonlibs/bin:$(dirname -- "$UV_BIN"):$PATH"
cd "$ROOT_DIR/artifacts/telegram-bot"
if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Could not find the configured Python 3.11 runtime at $PYTHON_BIN." >&2
  exit 127
fi

flock -n -E 99 "$LOCK_FILE" "$UV_BIN" run --project "$ROOT_DIR" --python "$PYTHON_BIN" --locked python main.py
status=$?

if [[ $status -eq 99 ]]; then
  echo "Telegram bot is already running."
  exit 0
fi

exit "$status"
