# Altare Deployment — STREAMVAULT CLOUD

Target: **one pre-recorded YouTube livestream running continuously in the Altare
cloud, independent of your Windows PC.** Altare runs the standard Docker image
(built from `infrastructure/altare/Dockerfile`, published to GHCR by
`.github/workflows/build-ghcr.yml`) — **no Altare SDK is used**; the application
only ever speaks its own authenticated HTTPS/WSS API.

## Prerequisites you provide
1. An Altare account/host able to run Docker containers with a persistent volume
   mount at `/data`.
2. Secrets generated before first deploy (never commit these):
   - `STREAMVAULT_SECRET_KEY` — ≥32 random chars (`openssl rand -hex 32`)
   - `STREAMVAULT_ENCRYPTION_KEY` — Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`)
   - YouTube stream key (entered later via the desktop wizard — stored encrypted
     on the server, **never returned by the API, never logged**)
3. Your YouTube RTMPS ingest URL + stream key from YouTube Studio.

## Deploy (Altare service)
1. Image: `ghcr.io/<your-github-owner>/streamvault-cloud:main` (or a pinned
   `v*` tag from GHCR). Altare pulls it from GHCR using your registry credentials
   if the image is private.
2. Mount a persistent volume at `/data` (writable by the container runtime user
   — the entrypoint tries to `chown` it when running as root).
3. Environment variables:

| Variable | Value | Notes |
|---|---|---|
| `STREAMVAULT_PROFILE` | `altare-cloud` | Explicit runtime profile (image sets it; override not needed) |
| `STREAMVAULT_ENV` | `production` | Image sets it |
| `STREAMVAULT_SECRET_KEY` | *your ≥32-char secret* | **Required** — session/JWT signing |
| `STREAMVAULT_ENCRYPTION_KEY` | *Fernet key* | **Required** — encrypts YouTube stream key at rest |
| `STREAMVAULT_CORS_ORIGINS` | `*` | Permissive in this profile (Bearer auth, no cookies) |
| `STREAMVAULT_PORT` / `PORT` | `8000` | Altare assigns the service port; entrypoint binds `0.0.0.0:$PORT` |
| `STREAMVAULT_DATABASE_URL` | `sqlite:////data/streamvault.db` | Persistent on `/data` (image default) |
| `STREAMVAULT_LOCAL_STORAGE_DIR` | `/data/media` | Image default |
| `STREAMVAULT_BACKUP_DIR` | `/data/backups` | Image default |
| `STREAMVAULT_FAKE_FFMPEG` | `0` | Real FFmpeg bundled in image (image default) |
| `STREAMVAULT_EMBEDDED_WORKER` | `0` | Worker runs as its own process in the same container (image default) |

4. Health check: `GET https://<your-altare-url>/health` → `{"status":"ok"}`.
   FFmpeg diag: `GET /health/ffmpeg` must report real FFmpeg, not the stub.

## First broadcast (desktop)
1. Install `desktop/release/StreamVault Cloud Setup 1.0.0.exe` (or run from
   `desktop/` via `npm run electron`). **No local FFmpeg is required.**
2. Desktop **Settings → API base URL**: `https://<your-altare-url>`.
3. Register or sign in. Upload ≥1 video (Media Library). Create a playlist with
   loop enabled.
4. Live Streams → New stream: destination = your YouTube RTMPS URL + stream key;
   source = playlist; quality (e.g. 720p); fallover optional; **Start stream**.
5. Desktop shows `LIVE` only after the cloud worker confirms advancing frames
   (`GET /monitoring/streams/{id}`: `worker.frames` increasing, `bitrate_kbps` > 0).
   `yt_status=INGESTING` means RTMPS output is verified; without YouTube Data API
   OAuth the public-LIVE status is verified in YouTube Studio itself.

## PC-shutdown independence
Close the desktop; shut down the Windows PC. The broadcast keeps running — the
FFmpeg worker lives in the Altare container reading `/data/media`, publishing
RTMPS to YouTube. Reopen the desktop later: state, uptime, and current video
reconcile from the server.

## Recovery
- Worker crash → supervisor restarts with backoff (max 10/h; beyond that the
  stream is marked FAILED and waits for you to press Start — it never loops
  forever on a bad key).
- Container/host restart → `restart: unless-stopped`-equivalent platform policy
  brings the container back; on boot it reconciles `desired_state=RUNNING`
  streams from `/data/streamvault.db` and resumes publishing.
- Bad YouTube key → `destination_failed` event + FAILED state; correct the key
  in the wizard and Start again.

## Operational
- Backups: `POST /admin/backups` (admin) → file in `/data/backups`; copy off-host
  periodically. Restore: stop container, `pg_restore`-equivalent for SQLite
  (copy file back), start container — desired states survive.
- Logs: container stdout (`/tmp/sv-api.log`, `sv-worker.log`, `sv-scheduler.log`
  inside the container) plus `/monitoring/logs` via the API.
- Metrics: `GET /metrics` (Prometheus text) scrapeable on the service port.
- Redeploy/rollback: pull the previous GHCR tag and restart the service; worker
  leases expire ≤30s so no duplicate publisher remains.

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| Container fails to bind port | Altare assigns `$PORT`; entrypoint uses `${PORT:-${STREAMVAULT_API_PORT:-8000}}` — confirm Altare passes PORT in its runtime env |
| `/data` not writable | Volume must be mounted at `/data` and owned by/writable as the container user (entrypoint chowns when root) |
| Stream won't go LIVE | `GET /monitoring/streams/{id}` → `last_error`; invalid YouTube key ⇒ FAILED, not a restart loop |
| Desktop can't reach API | Set Settings → API base URL to the Altare HTTPS URL; confirm CORS allows `*` (this profile) |

## What was NOT executed in this repo session
- `docker build` (no Docker on the dev machine) — the GHCR workflow performs the real build on push; static requirements (Dockerfile, entrypoint, workflow) are committed here.
- Real Altare service creation, real YouTube broadcast, and physical PC-shutdown test — operator steps with exact checklists above; to be reported with evidence when performed.
