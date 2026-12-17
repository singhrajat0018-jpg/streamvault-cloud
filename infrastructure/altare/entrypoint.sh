#!/usr/bin/env bash
# STREAMVAULT CLOUD — Altare single-container entrypoint.
# Runs as PID 1 so it owns signal handling: on SIGTERM it forwards to the
# API, scheduler, and FFmpeg worker children (including their ffmpeg
# subprocesses, same process group), then exits. No Altare SDK is used;
# the container only speaks its own authenticated HTTP API.
set -euo pipefail

PORT="${PORT:-${STREAMVAULT_API_PORT:-8000}}"
export PORT

# Requirement #6: persistent state on /data. Build-time chown is shadowed by
# the volume mount at runtime, so attempt it here when running as root.
mkdir -p /data/media /data/backups 2>/dev/null || true
if [ "$(id -u)" = "0" ]; then
  chown -R appuser:appuser /data /app 2>/dev/null || \
    echo "[entrypoint] warning: could not chown /data /app (volume may already be writable by appuser)" >&2
fi

# Requirement #3: single process supervisor. All three roles start here;
# each independently reconciles desired state from the SQLite DB on /data.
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

on_shutdown() {
  echo "[entrypoint] signal received — stopping scheduler, worker (and its ffmpeg processes), API" >&2
  kill -- -$$ 2>/dev/null || true   # whole process group incl. ffmpeg grandchildren
  wait 2>/dev/null || true
  exit 0
}
trap on_shutdown TERM INT

python -m app.scheduler_main >> /tmp/sv-scheduler.log 2>&1 &
SCHED_PID=$!
python -m app.worker_main >> /tmp/sv-worker.log 2>&1 &
WORKER_PID=$!
python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" >> /tmp/sv-api.log 2>&1 &
UVICORN_PID=$!

echo "[entrypoint] scheduler=$SCHED_PID worker=$WORKER_PID api=$UVICORN_PID port=$PORT" >&2

wait -n   # if any role exits, the container is unhealthy — shut down everything
on_shutdown
