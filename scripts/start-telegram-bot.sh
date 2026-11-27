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

if [[ "${1:-}" == "--background" ]]; then
  mkdir -p "$(dirname -- "$LOG_FILE")"
  exec >>"$LOG_FILE" 2>&1
fi

printf '%s STARTUP COMMAND EXECUTED (mode=%s)\n' \
  "$(date --iso-8601=seconds)" "${1:-workflow}"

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
    echo "STARTUP FAILED: required environment setting $required_env is missing; Telegram bot startup aborted." >&2
    exit 78
  fi
done

printf '%s ENVIRONMENT CHECK PASSED (required settings present; Python selector=%s)\n' \
  "$(date --iso-8601=seconds)" "$PYTHON_SELECTOR"

if [[ "${1:-}" == "--background" ]]; then
  if [[ -z "$SETSID_BIN" && -x /usr/bin/setsid ]]; then
    SETSID_BIN="/usr/bin/setsid"
  fi
  if [[ -z "$SETSID_BIN" ]]; then
    echo "STARTUP FAILED: could not find setsid; workspace boot cannot detach the Telegram worker." >&2
    exit 127
  fi
  printf '%s Workspace boot launching Telegram worker; startup log: %s\n' \
    "$(date --iso-8601=seconds)" "$LOG_FILE"
  "$SETSID_BIN" -f bash "$SCRIPT_PATH" --supervised >>"$LOG_FILE" 2>&1 </dev/null
  exit $?
fi

if [[ -n "${1:-}" && "$1" != "--supervised" ]]; then
  echo "Unknown startup mode: $1" >&2
  exit 64
fi

export PATH="$ROOT_DIR/.pythonlibs/bin:$(dirname -- "$UV_BIN"):$PATH"
cd "$ROOT_DIR/artifacts/telegram-bot"

flock -n -E 99 "$LOCK_FILE" bash -c '
  uv_bin="$1"
  root_dir="$2"
  python_selector="$3"
  cd "$root_dir/artifacts/telegram-bot" || exit 1

  printf "%s BOT INITIALIZATION STARTED (entrypoint=%s/artifacts/telegram-bot/main.py)\n" \
    "$(date --iso-8601=seconds)" "$root_dir"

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
