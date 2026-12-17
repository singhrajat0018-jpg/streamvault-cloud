# Altare Migration Plan — FOR APPROVAL (no source files modified yet)

Scope guardrails: standard Docker image only, **no Altare SDK/proprietary calls**; local-pc and Windows Service runtimes preserved; target = one continuously-looping pre-recorded YouTube stream on Altare, independent of the Windows PC. Audit: `docs/ALTARE_AUDIT.md` (G1–G10, A1–A3).

## Step 0 — Stabilise the base
Commit the in-tree Phase-2 local-pc work (65 tests green) so Altare changes land on a clean, revertable history. *(Requires your go-ahead to commit that parallel work as-is.)*

## Step 1 — Unified Altare image (`infrastructure/altare/Dockerfile`)
- Multi-stage build reusing the worker-Dockerfile pattern: builder venv → runtime `python:3.12.7-slim-bookworm` + **ffmpeg & ffprobe** (build asserts `ffmpeg -version`, `ffprobe -version`, libx264/aac encoders, rtmps protocol — build fails otherwise).
- Non-root `appuser`; copy `backend/app`, `migrations`, `alembic.ini`; `VOLUME /data`; `HEALTHCHECK` on `/health`.
- Image ENV pins the profile: `STREAMVAULT_PROFILE=altare-cloud`, `STREAMVAULT_DATABASE_URL=sqlite:////data/streamvault.db`, `STREAMVAULT_LOCAL_STORAGE_DIR=/data/media`, `STREAMVAULT_BACKUP_DIR=/data/backups`, `STREAMVAULT_EMBEDDED_WORKER=0`, `STREAMVAULT_FAKE_FFMPEG=0`, `STREAMVAULT_FFMPEG_BIN=ffmpeg`, `STREAMVAULT_FFPROBE_BIN=ffprobe`, `STREAMVAULT_MAX_CONCURRENT_STREAMS=1`.
- Labels: `org.streamvault.profile="altare-cloud"` (explicit runtime profile marker).

## Step 2 — Entrypoint (`infrastructure/altare/entrypoint.sh`)
1. `mkdir -p /data/media /data/backups`; best-effort `chown` to appuser (log a clear warning if the mount is read-only — deployment doc covers the fix).
2. Drop privileges (`runuser -u appuser`) for all app processes if started as root, else run directly.
3. Start `scheduler_main` and `worker_main` in background (prefixed logs); trap SIGTERM→forward to children+ffmpeg workers.
4. `exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-${STREAMVAULT_API_PORT:-8000}}` (G1; supports assumptions A1 both ways).
Migrations run via existing `init_db()` (Alembic + pre-migration backup to `/data/backups`) in both API and worker — idempotent.

## Step 3 — Minimal config change (`backend/app/core/config.py` only)
- `resolved_profile()` learns `altare-cloud` (explicit env wins before the production⇒cloud fallback).
- `validate_for_altare_cloud()`: strong `SECRET_KEY` + valid Fernet key required, fake-FFmpeg forbidden, embedded worker forbidden — **but SQLite permitted only when its path is under `/data`** (scoped exception to G2). No other validation weakened; local-pc/cloud/development behaviour unchanged.

## Step 4 — GHCR publishing (`.github/workflows/build-ghcr.yml`)
On push to `main` and on `v*` tags: `docker/build-push-action` building `infrastructure/altare/Dockerfile`, publishing `ghcr.io/${{ github.repository_owner }}/streamvault-cloud` with `sha` + `main`/`latest`(tags) tags; `permissions: packages: write`; login via `GITHUB_TOKEN`. No hardcoded owner/image names, no Altare credentials anywhere.

## Step 5 — Deployment documentation (`docs/ALTARE_DEPLOYMENT.md`)
Create the Altare service from the GHCR image → mount `/data` volume → set env (full table: secrets to **generate** (`SECRET_KEY`, Fernet key), YouTube stream key entered later in the desktop, never in env) → confirm assigned `$PORT` (A1) → health check `/health` → desktop: Settings → API URL = Altare HTTPS URL → register/login → upload videos → playlist (loop) → wizard (YouTube RTMPS URL + key) → Start → verify LIVE (frames/bitrate in desktop; `yt_status=INGESTING`) → **close desktop + shut down PC** → broadcast continues (worker in container). Includes redeploy/rollback (previous GHCR tag), log access, backup (`/admin/backups` → `/data/backups`), and troubleshooting (port not bound, /data not writable, DB locked).

## Step 6 — Verification (honest labelling)
- New unit tests: altare-cloud profile resolution + validation (SQLite outside /data rejected; inside accepted; weak secrets rejected); entrypoint/Dockerfile static checks (PORT honouring, /data paths, ffmpeg asserts).
- Full suite re-run (65 + new tests must stay green — local-pc/Windows paths regression-checked by their existing tests).
- `docker build` locally: **NOT EXECUTED if Docker remains unavailable on this machine** — will be reported as such, with the GHCR workflow as the build proof once pushed. Real Altare deploy + YouTube broadcast + PC-shutdown test are operator steps with exact checklists (never claimed without evidence).

## Explicitly NOT changed
`desktop/`, `streaming/source_bridge/`, `backend/app/run_dev.py`, `service_main.py`, `service_core.py`, `bootstrap_local.py`, `core/paths.py`, `core/local_runtime.py` behaviour for local-pc, compose/Hetzner provisioning. No Altare SDK added; the app only ever speaks its own authenticated HTTP API.

## Decisions needed from you
1. **CORS for altare-cloud** (G7): (a) allow `*` in this profile (Bearer-token API, no cookies — simplest for the Electron desktop), or (b) restrict to your Altare URL (web clients only; desktop may need the wildcard anyway).
2. **Database**: (a) SQLite on `/data` (recommended for the one-stream target), or (b) require external PostgreSQL URL at deploy time.
3. Approve **Step 0** (commit the in-tree local-pc work as the base) — or prefer Altare work committed separately first.

*Implementation begins only after your approval, per instructions.*
