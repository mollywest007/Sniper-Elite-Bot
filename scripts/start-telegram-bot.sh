#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
SCRIPT_PATH="$SCRIPT_DIR/$(basename -- "${BASH_SOURCE[0]}")"
LOCK_FILE="${TMPDIR:-/tmp}/phase-snipe-telegram-bot.lock"
LOG_FILE="${TMPDIR:-/tmp}/phase-snipe-telegram-bot.log"
STARTUP_LOG="$ROOT_DIR/generated-artifacts/telegram-startup.log"
UV_BIN="$(command -v uv 2>/dev/null || true)"
PYTHON_BIN="$ROOT_DIR/.pythonlibs/bin/python"
SETSID_BIN="$(command -v setsid 2>/dev/null || true)"

mkdir -p "$(dirname -- "$STARTUP_LOG")" 2>/dev/null || true

startup_log() {
  local line
  line="$(date --iso-8601=seconds) $*"
  printf '%s\n' "$line"
  printf '%s\n' "$line" >>"$STARTUP_LOG" 2>/dev/null || true
}

if [[ "${REPLIT_ONBOOT_HOOK:-}" == "1" ]]; then
  startup_log "REPLIT ONBOOT HOOK INVOKED"
  unset REPLIT_ONBOOT_HOOK
fi

if [[ "${1:-}" == "--boot" ]]; then
  startup_log "REPLIT ONBOOT HOOK INVOKED"
  set -- --supervised
fi

if [[ "${1:-}" == "--background" ]]; then
  mkdir -p "$(dirname -- "$LOG_FILE")"
  exec >>"$LOG_FILE" 2>&1
fi

startup_log "STARTUP COMMAND EXECUTED (mode=${1:-workflow})"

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
  startup_log "STARTUP FAILED: could not find uv in the workspace PATH or Nix store"
  exit 127
fi

for required_env in TELEGRAM_BOT_TOKEN DATABASE_URL; do
  if [[ -z "${!required_env:-}" ]]; then
    startup_log "STARTUP FAILED: required environment setting $required_env is missing; Telegram bot startup aborted"
    exit 78
  fi
done

startup_log "ENVIRONMENT CHECK PASSED (required settings present; Python selector=$PYTHON_SELECTOR)"

if [[ "${1:-}" == "--background" ]]; then
  if [[ -z "$SETSID_BIN" && -x /usr/bin/setsid ]]; then
    SETSID_BIN="/usr/bin/setsid"
  fi
  if [[ -z "$SETSID_BIN" ]]; then
    startup_log "STARTUP FAILED: could not find setsid; background worker cannot detach"
    exit 127
  fi
  startup_log "BACKGROUND WORKER LAUNCHING (worker log=$LOG_FILE)"
  "$SETSID_BIN" -f bash "$SCRIPT_PATH" --supervised >>"$LOG_FILE" 2>&1 </dev/null
  status=$?
  startup_log "BACKGROUND WORKER LAUNCH COMMAND EXITED (status=$status)"
  exit "$status"
fi

if [[ -n "${1:-}" && "$1" != "--supervised" ]]; then
  startup_log "STARTUP FAILED: unknown startup mode $1"
  exit 64
fi

export PATH="$ROOT_DIR/.pythonlibs/bin:$(dirname -- "$UV_BIN"):$PATH"
cd "$ROOT_DIR/artifacts/telegram-bot"

flock -n -E 99 "$LOCK_FILE" bash -c '
  uv_bin="$1"
  root_dir="$2"
  python_selector="$3"
  startup_log_file="$4"
  cd "$root_dir/artifacts/telegram-bot" || exit 1

  log_event() {
    local line
    line="$(date --iso-8601=seconds) $*"
    printf "%s\n" "$line"
    printf "%s\n" "$line" >>"$startup_log_file" 2>/dev/null || true
  }

  log_event "BOT INITIALIZATION STARTED (entrypoint=$root_dir/artifacts/telegram-bot/main.py)"

  restart_delay=2
  attempt=0
  while true; do
    attempt=$((attempt + 1))
    started_at=$SECONDS
    log_event "BOT PROCESS STARTING (attempt=$attempt)"
    "$uv_bin" run --project "$root_dir" --python "$python_selector" --locked python main.py
    status=$?

    if (( SECONDS - started_at >= 60 )); then
      restart_delay=2
    fi

    log_event "BOT PROCESS EXITED (status=$status; restart_in=${restart_delay}s)"
    sleep "$restart_delay"
    restart_delay=$((restart_delay * 2))
    if (( restart_delay > 30 )); then
      restart_delay=30
    fi
  done
' phase-snipe-supervisor "$UV_BIN" "$ROOT_DIR" "$PYTHON_SELECTOR" "$STARTUP_LOG"
status=$?

if [[ $status -eq 99 ]]; then
  startup_log "DUPLICATE START PREVENTED (another bot process holds the lock)"
  exit 0
fi

exit "$status"
