# Altare Pre-Deployment Checklist — STREAMVAULT CLOUD

Status: **READY FOR REVIEW** — all hardening changes committed (`1cc29b1`..HEAD). No real Altare deployment, YouTube broadcast, or PC-shutdown test has been executed; every item below is either (a) statically verified in code/tests, or (b) an operator step to perform at deploy time.

Target: one pre-recorded YouTube livestream running continuously in the Altare container, independent of the user's Windows PC.

## 1. Code & tests (verified locally)
- [ ] Full backend suite green: **73/73 tests pass** (pytest, incl. altare-cloud profile validation, real-FFmpeg encode, 90s soak, kill/recovery/reconcile, migration up/down).
- [ ] `validate_for_altare_cloud()`: rejects SQLite outside `/data`, weak secret, invalid Fernet key, fake FFmpeg, embedded worker; accepts `/data` paths + strong secrets.
- [ ] `STREAMVAULT_SKIP_MIGRATIONS`: entrypoint runs Alembic once; children skip Alembic (integrity check only) — no concurrent migration race.
- [ ] `commit_with_retry()` used at all ~20 supervisor commit sites (multi-process SQLite on /data, WAL + busy_timeout + retry).
- [ ] local-pc profile, Windows Service runtime, and desktop untouched (their tests still pass).

## 2. Docker image (`infrastructure/altare/Dockerfile`)
- [ ] Multi-stage build; runtime `python:3.12.7-slim-bookworm`.
- [ ] Real `ffmpeg` + `ffprobe` installed via apt; build **fails** if `libx264`, `aac`, or `rtmps` missing (assertions run at build).
- [ ] Non-root user `appuser` (uid 10002); `VOLUME /data`; `EXPOSE 8000`.
- [ ] No secrets in any layer/ENV (secrets injected at runtime only).
- [ ] Build target platform: `linux/amd64` (GHCR workflow).
- [ ] **(NOT EXECUTED)** `docker build` — Docker not available on this machine; the GHCR workflow performs the real build on push to `main`/`v*`.

## 3. Entrypoint (`infrastructure/altare/entrypoint.sh`)
- [ ] PID 1 owns signal handling: `trap ... TERM/INT` → `kill -s SIGNAL -- -$$` (whole process group incl. ffmpeg grandchildren).
- [ ] Graceful shutdown: SIGTERM → wait up to `STREAMVAULT_SHUTDOWN_GRACE_SECONDS` (default 15s) → SIGKILL stragglers → reap. Worker stops its ffmpeg with its own 8s grace inside this window.
- [ ] Startup ordering: Alembic migrations run **once** in entrypoint before any child starts.
- [ ] `/data` writability verified as effective user before starting; exits 1 with a clear message if not writable.
- [ ] Child-PID tracking; if any role exits, the container shuts down all roles (unhealthy → restart policy).
- [ ] Privilege drop: root → `runuser -u appuser` (or `su`); runs directly if already non-root.

## 4. Networking & health
- [ ] API binds `0.0.0.0:${PORT:-$STREAMVAULT_API_PORT:8000}` — honors Altare-assigned `$PORT`.
- [ ] HEALTHCHECK uses `http://127.0.0.1:${PORT:-8000}/health` (runtime port, not hardcoded 8000).
- [ ] `/health` returns `{"status":"ok"}`; `/health/ffmpeg` reports real FFmpeg (not stub).

## 5. CI / image publication (`.github/workflows/build-ghcr.yml`)
- [ ] Triggers: push to `main`, `v*` tags, workflow_dispatch.
- [ ] `permissions: packages: write, contents: read`; login via `${{ github.token }}` (no hardcoded credentials).
- [ ] Image: `ghcr.io/${{ github.repository_owner }}/streamvault-cloud` with `sha` + `main`/`latest`(tags); dynamic owner (no hardcoded names).
- [ ] `platforms: linux/amd64`; GHCA cache.
- [ ] **(NOT EXECUTED)** workflow run — requires a GitHub push; not triggered in this session.

## 6. Secrets & credential handling
- [ ] Dockerfile contains no `SECRET_KEY`, `ENCRYPTION_KEY`, DB password, or YouTube key.
- [ ] Required runtime secrets: `STREAMVAULT_SECRET_KEY` (≥32 random), `STREAMVAULT_ENCRYPTION_KEY` (Fernet). `validate_for_production`/`validate_for_altare_cloud` fail startup if missing/invalid.
- [ ] YouTube stream key: entered once via desktop wizard, Fernet-encrypted at rest, write-only API (never returned), scrubbed from ffmpeg stderr before logging/events.
- [ ] **Accepted risk (documented):** the key is in ffmpeg's argv → visible in `/proc/<pid>/cmdline` to root/platform and to appuser's own processes. Single-user container; no practical ffmpeg alternative. Mitigate via platform process-table restrictions if required.

## 7. Operator deploy steps (perform at Altare, then check off)
- [ ] Create Altare service from `ghcr.io/<owner>/streamvault-cloud:main` (or a pinned `v*` tag).
- [ ] Mount a writable persistent volume at `/data`.
- [ ] Set runtime env: `STREAMVAULT_SECRET_KEY`, `STREAMVAULT_ENCRYPTION_KEY`, `STREAMVAULT_CORS_ORIGINS`, `PORT` (Altare-assigned); `STREAMVAULT_PROFILE=altare-cloud` and production defaults are baked into the image.
- [ ] Confirm health: `GET https://<altare-url>/health` → ok; `/health/ffmpeg` → real ffmpeg.
- [ ] Desktop: Settings → API base URL = `https://<altare-url>`; register/sign in.
- [ ] Upload ≥1 video → playlist (loop enabled) → Live Streams → New stream (YouTube RTMPS URL + key) → Start.
- [ ] Confirm `LIVE` only after worker-confirmed frames (desktop: frames increasing, bitrate > 0).
- [ ] **Close desktop; shut down Windows PC.** Observe broadcast continuing (phone/other device). Confirm playlist loops. (Physical test — **NOT EXECUTED**, must be performed with evidence.)
- [ ] Reopen desktop: state reconciles from server (uptime/current video continuous).

## 8. Recovery & operations
- [ ] Worker crash → supervisor restarts with backoff (max 10/h; beyond = FAILED, awaits manual Start — no infinite loop).
- [ ] Bad YouTube key → `destination_failed` event + FAILED, no restart loop; correct key → Start again.
- [ ] Container/host restart → services come back; workers reconcile `desired_state=RUNNING` streams from `/data/streamvault.db` and resume publishing (broadcast interruption is honest, not hidden).
- [ ] Backup: `POST /admin/backups` → file in `/data/backups`; copy off-host. Restore: copy DB file back, restart container — desired states survive.

## Still pending (honestly NOT EXECUTED)
| Item | Why | Required evidence |
|---|---|---|
| `docker build` of Altare image | No Docker on dev machine | Successful `docker build -t ... infrastructure/altare` |
| GHCR workflow run | No push performed in this session | Workflow green, image present in GHCR |
| Real Altare service + health | No Altare account | `GET /health` 200 from the Altare URL |
| Real YouTube broadcast | No YouTube credentials | YouTube Studio shows ingest healthy; desktop `LIVE` |
| PC-shutdown independence | Physical test required | Broadcast continues after PC fully off |
| Cloud restart recovery | Requires Altare service | Stream resumes after container/host restart |
