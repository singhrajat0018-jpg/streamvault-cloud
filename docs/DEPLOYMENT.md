# Deployment

## Cloud (recommended path)
1. Provision a persistent host (Hetzner CPX41+ or dedicated vCPU, ≥4 cores for 1080p x264 veryfast; NVENC/AMF if GPU host chosen — set `STREAMVAULT_ENCODER=nvenc`).
2. Install Docker, clone repo, `cp .env.example .env`, fill real secrets
   (`STREAMVAULT_ENCRYPTION_KEY` via the Fernet one-liner in `.env.example`).
3. `docker compose up -d --build` — Postgres, Redis, API, scheduler, worker, RTMP input gateway, HTTPS proxy.
4. Verify: `curl https://<host>/health` and `/health/ffmpeg` (worker image contains ffmpeg+ffprobe).
5. Create admin via `POST /auth/register`; open the desktop app, set API base URL to `https://<host>`.
Provisioning checks (storage writable, ffmpeg present, RTMPS reachable) are in
`GET /monitoring/workers` + worker boot logs — never deploy with placeholder secrets.

## Migrations
`cd backend && alembic upgrade head` (SQLite dev: `STREAMVAULT_DATABASE_URL=sqlite:///./streamvault.db`).

## Rollback
Pin previous image tags (`docker compose pull` with prior digest), `alembic downgrade <prev>`, restart. Worker leases expire ≤60s so a rolled-back control plane re-acquires cleanly.

## Local dev
See README. `STREAMVAULT_FAKE_FFMPEG=1` swaps the encoder for a stats-emitting stub so the full lifecycle runs on machines without FFmpeg. Production must use real FFmpeg (`infrastructure/docker/Dockerfile.worker`).

## Desktop installer
`cd desktop && npm run dist` (electron-builder → Windows NSIS installer in `desktop/release/`). The installer needs **no** local FFmpeg for cloud streaming; the source bridge (`streaming/source_bridge`) lists its own capture requirements.
