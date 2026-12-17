#!/usr/bin/env bash
# STREAMVAULT CLOUD — Altare single-container entrypoint (PID 1).
#
# Runs the three process roles as children and owns signal handling:
#   scheduler_main   — writes desired_state into SQLite (no publishing)
#   worker_main      — supervisor + FFmpeg publisher; reconciles leases
#   uvicorn          — authenticated HTTPS-capable API (bound to $PORT)
#
# No Altare SDK is used; the container only speaks its own authenticated HTTP API.
# Persistent state (SQLite DB, media, backups) lives only on the volume at /data.
set -euo pipefail

PORT="${PORT:-${STREAMVAULT_API_PORT:-8000}}"
export PORT

GRACE_SECONDS="${STREAMVAULT_SHUTDOWN_GRACE_SECONDS:-15}"
CHILDREN=()

# ---------------------------------------------------------------- /data check
# Requirement #6: persistent state on /data. Build-time chown is shadowed by
# the volume mount at runtime, so verify we can write as the effective user
# before starting anything — fail loud instead of failing silent later.
mkdir -p /data/media /data/backups 2>/dev/null || true
if ! touch /data/.sv-write-test 2>/dev/null; then
  echo "[entrypoint] ERROR: /data is not writable by user $(id -un) (uid $(id -u))." >&2
  echo "[entrypoint] Mount a writable volume at /data (or run the container with write access)." >&2
  exit 1
fi
rm -f /data/.sv-write-test

# Best-effort chown when running as root (volume may arrive root-owned).
if [ "$(id -u)" = "0" ]; then
  chown -R appuser:appuser /data /app 2>/dev/null || \
    echo "[entrypoint] warning: could not chown /data /app (volume may already be writable by appuser)" >&2
fi

# ---------------------------------------------------------------- run once
run_app() {
  local cmd=("$@")
  if [ "$(id -u)" = "0" ]; then
    if command -v runuser >/dev/null 2>&1; then
      runuser -u appuser -- "${cmd[@]}"
    elif command -v su >/dev/null 2>&1; then
      su -s /bin/sh -c "$*" appuser
    else
      echo "[entrypoint] warning: cannot drop privileges (no runuser/su); running as root" >&2
      "${cmd[@]}"
    fi
  else
    "${cmd[@]}"
  fi
}

# ---------------------------------------------------------------- migrations once
# Requirement #3: run Alembic exactly once (entrypoint), then children skip it
# via STREAMVAULT_SKIP_MIGRATIONS=1 and only run the integrity check.
echo "[entrypoint] running database migrations (alembic upgrade head)" >&2
run_app python -m alembic upgrade head
export STREAMVAULT_SKIP_MIGRATIONS=1

# ---------------------------------------------------------------- start children
python -m app.scheduler_main >> /tmp/sv-scheduler.log 2>&1 &
CHILDREN+=("$!")   # scheduler

python -m app.worker_main >> /tmp/sv-worker.log 2>&1 &
CHILDREN+=("$!")   # worker (owns ffmpeg subprocesses)

python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" >> /tmp/sv-api.log 2>&1 &
CHILDREN+=("$!")   # API

echo "[entrypoint] children: ${CHILDREN[*]} port=$PORT" >&2

# ---------------------------------------------------------------- signals
on_shutdown() {
  local sig="${1:-TERM}"
  echo "[entrypoint] signal ${sig} — graceful shutdown of ${#CHILDREN[@]} children" >&2
  # Tell every child (and ffmpeg grandchildren in the same process group) to stop.
  kill -s "$sig" -- "-$$" 2>/dev/null || true

  # Wait for graceful exit (worker stops ffmpeg with its own 8s grace inside this window).
  local elapsed=0
  while [ $elapsed -lt "$GRACE_SECONDS" ]; do
    local alive=0
    for pid in "${CHILDREN[@]}"; do
      if kill -0 "$pid" 2>/dev/null; then alive=1; fi
    done
    [ $alive -eq 0 ] && break
    sleep 1
    elapsed=$((elapsed + 1))
  done

  # Escalation: SIGKILL anything still alive, then reap.
  for pid in "${CHILDREN[@]}"; do
    kill -9 "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
  echo "[entrypoint] shutdown complete" >&2
}
trap 'on_shutdown TERM; exit 143' TERM   # 128 + 15
trap 'on_shutdown INT; exit 130' INT      # 128 + 2

# ---------------------------------------------------------------- wait
# If any role exits unexpectedly, the container is unhealthy — shut down everything.
wait -n || true
child_rc=$?
on_shutdown TERM
exit "$child_rc"
