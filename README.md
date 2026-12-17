# STREAMVAULT CLOUD — 24/7 Automated Live Streaming Platform

A control-plane (Electron desktop) + persistent cloud worker system. The desktop
app never encodes. FFmpeg workers run on always-on cloud hosts, read media from
object storage, loop playlists indefinitely, publish RTMPS to YouTube, survive
desktop shutdown / PC shutdown, recover after crashes, and reconcile desired
state from PostgreSQL after any restart. Live camera/screen/mic is captured by a
local bridge into the cloud input gateway; on disconnect the cloud switches to a
fallback playlist and switches back when the source returns.

## Quick start (local dev — works without Docker/FFmpeg/YouTube account)

```powershell
cd backend
pip install -r requirements.txt
$env:STREAMVAULT_FAKE_FFMPEG="1"       # stub encoder for local proof (never in prod)
python -m app.run_dev                   # API on http://127.0.0.1:8000  (/docs = OpenAPI)
# second shell (desktop):
cd ..\desktop
npm install
npm run dev                             # Vite UI;  npm run electron  for the desktop shell
```

With a real FFmpeg binary present (`ffmpeg` on PATH, or in the worker container)
unset `STREAMVAULT_FAKE_FFMPEG` and workers encode/publish for real.

## Production (cloud)

See `docs/DEPLOYMENT.md`: `docker compose` on a persistent host (Hetzner CPX/
dedicated vCPU recommended — see `docs/ARCHITECTURE.md` §Cloud & cost), managed
Postgres + Redis (or the compose services), object storage (S3-compatible),
HTTPS reverse proxy, `.env` from `.env.example`. **Never** serverless for the
encoder; never placeholder secrets.

## Repo map

| Path | What |
|---|---|
| `desktop/` | Electron + React + TS + Vite + Tailwind control center |
| `backend/app/api` | REST + WebSocket API |
| `backend/app/models` | SQLAlchemy models (all §16 entities) |
| `backend/app/streaming` | FFmpeg worker, supervisor, leases, fallback watcher |
| `streaming/source_bridge` | Local camera/mic/screen capture agent |
| `streaming/input_gateway` | Cloud RTMP/SRT ingest (nginx-rtmp) |
| `infrastructure/docker` | Backend + worker images, compose |
| `docs/` | Architecture, API, Deployment, Security, Operations, `PHASE9_MULTISTREAM.md` (5-stream capacity, placement, autoscaling, benchmarks) |

## Phase 9 status (production hardening)
Implemented & locally tested: production secret fail-fast, Hetzner provisioning service behind an explicit cost-confirmation gate, cost-estimate engine + budget enforcement, hardened Docker/compose (non-root, healthchecks, Prometheus `/metrics`), real-FFmpeg worker hardening (CR-stats reader, OUTPUT_* states, stall watchdog, restart budget, lease fencing, tick reconciliation), YouTube Data API v3 service (OAuth/broadcast/bind/status with INGESTING≠YOUTUBE_LIVE), alerts engine + webhook, backup service. **Not executed** (no Docker/cloud/YouTube credentials on the dev machine): Docker builds, cloud deployment, real YouTube broadcast, physical PC-shutdown test, cloud reboot, 24-hour soak (a real 90-second FFmpeg soak passed — see `docs/reports/24_HOUR_SOAK_TEST.md`). Full matrix: `docs/PHASE_9_ACCEPTANCE_REPORT.md`; audit: `docs/PHASE_9_AUDIT.md`.

## Honesty rules enforced by this codebase

- A stream shows **LIVE** only after the worker confirms advancing output frames.
- Stream keys are Fernet-encrypted at rest, never returned by the API, never logged.
- One stream = one worker lease (DB lease + Redis lock when present). Idempotent start/stop.
- No shell strings: FFmpeg is spawned from argument arrays only.
- Tests claim only what they executed: `cd backend && python -m pytest tests -q`.
