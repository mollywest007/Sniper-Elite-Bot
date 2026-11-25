#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
LOCK_FILE="${TMPDIR:-/tmp}/phase-snipe-telegram-bot.lock"
UV_BIN="$(command -v uv 2>/dev/null || true)"
PYTHON_BIN="$ROOT_DIR/.pythonlibs/bin/python"

if [[ -z "$UV_BIN" ]]; then
  for candidate in /nix/store/*-uv-*/bin/uv; do
    if [[ -x "$candidate" ]]; then
      UV_BIN="$candidate"
      break
    fi
  done
fi

if [[ -x "$PYTHON_BIN" ]] \
  && "$PYTHON_BIN" -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 11))' \
    >/dev/null 2>&1; then
  PYTHON_SELECTOR="$PYTHON_BIN"
else
  PYTHON_SELECTOR="3.11"
fi

if [[ -z "$UV_BIN" ]]; then
  echo "Could not find uv in the workspace PATH or Nix store." >&2
  exit 127
fi

for required_env in TELEGRAM_BOT_TOKEN DATABASE_URL; do
  if [[ -z "${!required_env:-}" ]]; then
    echo "Required environment setting $required_env is missing; Telegram bot was not started." >&2
    exit 78
  fi
done

export PATH="$ROOT_DIR/.pythonlibs/bin:$(dirname -- "$UV_BIN"):$PATH"
cd "$ROOT_DIR/artifacts/telegram-bot"

flock -n -E 99 "$LOCK_FILE" bash -c '
  uv_bin="$1"
  root_dir="$2"
  python_selector="$3"
  cd "$root_dir/artifacts/telegram-bot" || exit 1

  restart_delay=2
  while true; do
    started_at=$SECONDS
    "$uv_bin" run --project "$root_dir" --python "$python_selector" --locked python main.py
    status=$?

    if (( SECONDS - started_at >= 60 )); then
      restart_delay=2
    fi

    printf "Telegram bot process exited with status %s; restarting in %ss.\\n" \
      "$status" "$restart_delay" >&2
    sleep "$restart_delay"
    restart_delay=$((restart_delay * 2))
    if (( restart_delay > 30 )); then
      restart_delay=30
    fi
  done
' phase-snipe-supervisor "$UV_BIN" "$ROOT_DIR" "$PYTHON_SELECTOR"
status=$?

if [[ $status -eq 99 ]]; then
  echo "Telegram bot is already running."
  exit 0
fi

exit "$status"
