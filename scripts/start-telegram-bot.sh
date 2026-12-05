#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
SCRIPT_PATH="$SCRIPT_DIR/$(basename -- "${BASH_SOURCE[0]}")"
LOCK_FILE="/tmp/phase-snipe-telegram-bot.lock"
STARTUP_LOG="$ROOT_DIR/generated-artifacts/telegram-startup.log"
BOOT_WAIT_ATTEMPTS=60
BOOT_WAIT_SECONDS=3
UV_BIN="$(command -v uv 2>/dev/null || true)"
PYTHON_BIN="$ROOT_DIR/.pythonlibs/bin/python"

mkdir -p "$(dirname -- "$STARTUP_LOG")" 2>/dev/null || true

startup_log() {
  local line
  line="$(date --iso-8601=seconds) $*"
  printf '%s\n' "$line"
  printf '%s\n' "$line" >>"$STARTUP_LOG" 2>/dev/null || true
}

mode="${1:-workflow}"
case "$mode" in
  --boot)
    startup_log "WORKSPACE BOOT: onBoot launcher executed"
    # Return from the boot hook quickly; the child waits for Secrets and owns
    # the same lock used by the foreground Run workflow.
    nohup bash "$SCRIPT_PATH" --boot-child </dev/null >/dev/null 2>&1 &
    startup_log "BOOT SUPERVISOR STARTED (pid=$!)"
    exit 0
    ;;
  workflow|--boot-child)
    ;;
  *)
    startup_log "STARTUP FAILED: unknown startup mode $mode"
    exit 64
    ;;
esac

if [[ "$mode" == "--boot-child" ]]; then
  startup_log "WORKSPACE START: Telegram Bot boot child started"
else
  startup_log "WORKSPACE START: Telegram Bot workflow command executed"
fi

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

# A boot hook may start before Replit injects Secrets. Check both the current
# environment and a fresh login shell, without ever printing the token.
for ((attempt = 1; attempt <= BOOT_WAIT_ATTEMPTS; attempt++)); do
  token="${BOT_TOKEN:-${TELEGRAM_BOT_TOKEN:-}}"
  token_source="launcher environment"
  if [[ -z "$token" ]]; then
    token="$(
      bash -lc 'printf "%s" "${BOT_TOKEN:-${TELEGRAM_BOT_TOKEN:-}}"' 2>/dev/null
    )"
    token_source="fresh login shell"
  fi

  if [[ -z "$token" && -f "$ROOT_DIR/.bot_token" ]]; then
    IFS= read -r token <"$ROOT_DIR/.bot_token" || [[ -n "$token" ]]
    token_source="ignored project token file"
  fi

  if [[ -n "$token" ]]; then
    export BOT_TOKEN="$token"
    unset token
    startup_log "SECRET FOUND (attempt=$attempt/$BOOT_WAIT_ATTEMPTS; source=$token_source)"
    break
  fi

  startup_log "SECRET NOT YET AVAILABLE (attempt=$attempt/$BOOT_WAIT_ATTEMPTS)"
  if (( attempt < BOOT_WAIT_ATTEMPTS )); then
    sleep "$BOOT_WAIT_SECONDS"
  fi
done

if [[ -z "${BOT_TOKEN:-}" ]]; then
  startup_log "STARTUP FAILED: Telegram token was unavailable after $((BOOT_WAIT_ATTEMPTS * BOOT_WAIT_SECONDS)) seconds"
  exit 78
fi

for required_env in DATABASE_URL; do
  if [[ -z "${!required_env:-}" ]]; then
    startup_log "STARTUP FAILED: required environment setting $required_env is missing; Telegram bot startup aborted"
    exit 78
  fi
done

startup_log "ENVIRONMENT CHECK PASSED (DATABASE_URL present; token is validated by the bot process; Python selector=$PYTHON_SELECTOR)"

if [[ $# -gt 1 ]]; then
  startup_log "STARTUP FAILED: unexpected additional startup arguments"
  exit 64
fi

export PATH="$ROOT_DIR/.pythonlibs/bin:$(dirname -- "$UV_BIN"):$PATH"
cd "$ROOT_DIR/artifacts/telegram-bot"

flock -n -E 99 "$LOCK_FILE" bash -c '
  uv_bin="$1"
  root_dir="$2"
  python_selector="$3"
  startup_log_file="$4"
  bot_dir="$root_dir/artifacts/telegram-bot"
  cd "$bot_dir" || exit 1

  log_event() {
    local line
    line="$(date --iso-8601=seconds) $*"
    printf "%s\n" "$line"
    printf "%s\n" "$line" >>"$startup_log_file" 2>/dev/null || true
  }

  # A managed bot holds this lock. If this process acquired it, only an
  # unmanaged orphan can remain; stop that exact entry point before polling.
  cleaned_count="$(python - "$bot_dir" <<'PY'
import os
import signal
import sys
import time

bot_dir = os.path.realpath(sys.argv[1])
victims = []
for entry in os.listdir("/proc"):
    if not entry.isdigit():
        continue
    pid = int(entry)
    try:
        executable = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
        args = [
            part for part in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
            if part
        ]
        cwd = os.path.realpath(os.readlink(f"/proc/{pid}/cwd"))
    except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
        continue
    if executable.startswith("python") and cwd == bot_dir and args[-1:] == [b"main.py"]:
        victims.append(pid)

for pid in victims:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
time.sleep(1)
for pid in victims:
    try:
        os.kill(pid, 0)
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
print(len(victims))
PY
)"
  log_event "STALE BOT PROCESS CLEANUP: terminated $cleaned_count unmanaged bot process(es)"
  log_event "BOT INITIALIZATION STARTED (entrypoint=$root_dir/artifacts/telegram-bot/main.py)"

  restart_delay=2
  attempt=0
  while true; do
    attempt=$((attempt + 1))
    started_at=$SECONDS
    log_event "BOT PROCESS STARTING (attempt=$attempt)"
    set +e
    "$uv_bin" run --project "$root_dir" --python "$python_selector" --locked python main.py \
      2>&1 | tee -a "$startup_log_file"
    status=${PIPESTATUS[0]}
    set -e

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
