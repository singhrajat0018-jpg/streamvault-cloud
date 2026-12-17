# PHASE 9 — Production Deployment

## Topology
Single always-on host (Hetzner CPX/dedicated) running Docker Compose: Postgres, Redis (password), API (embedded worker OFF), scheduler (desired-state only), FFmpeg worker(s), RTMP input gateway, Prometheus, HTTPS proxy. Desktop connects via HTTPS/WSS to the proxy. Scale by adding worker hosts/replicas — Postgres leases guarantee one publisher per stream.

## Deploy (first time)
1. Provision host — either manually, or via the API: `POST /cloud/quote` → review cost → `POST /cloud/provision {confirm:true, confirm_monthly_usd:<quote>}` (admin, `STREAMVAULT_CLOUD_PROVIDER=hetzner`, `HCLOUD_TOKEN` set). No resources are created without that explicit confirmation.
2. On the host: install Docker, clone repo, copy `.env.example` → `.env` with **real** secrets: `STREAMVAULT_SECRET_KEY` (≥32 random chars), `STREAMVAULT_ENCRYPTION_KEY` (Fernet `generate_key()`), `DB_PASS`, `REDIS_PASS`, CORS allow-list, `STREAMVAULT_ENV=production`. The API/worker **refuse to start** with missing/placeholder/dev secrets or fake-FFmpeg enabled.
3. TLS: mount real certs into the `certs` volume (or let the entrypoint self-sign for staging only).
4. `docker compose up -d --build`. Verify: `curl https://<host>/health`, `/health/ffmpeg`, Prometheus at `127.0.0.1:9090` (host-local).
5. Hetzner firewall: allow 80/443 publicly; restrict 1935 to your bridge/encoder source IPs; keep 8000/9090 closed (loopback-bound).
6. Register admin (`POST /auth/register` — first user, then restrict), open desktop, set API URL to `https://<host>`.

## Verify real FFmpeg in the worker image (TEST D)
`docker compose exec worker-a ffmpeg -version` + `ffprobe -version`; the Dockerfile build itself asserts libx264/aac/rtmps presence and fails otherwise.

## Upgrades / rollback
Pull new images (pinned tags / digests), `docker compose up -d`, Alembic runs on API boot. Rollback: redeploy previous digests; DB downgrade only with a verified backup (see DISASTER_RECOVERY). Worker leases expire ≤30 s, so a rolled-back control plane re-acquires cleanly; expect a brief broadcast interruption on worker replacement — events record it honestly.

## What was NOT executed in the Phase 9 session
Docker image builds and compose-up (no Docker on the dev machine), cloud provisioning (no Hetzner credentials; creation also requires your explicit confirmation), real YouTube broadcast, physical PC-shutdown test, cloud reboot test, 24-hour soak. Procedures: `YOUTUBE_VALIDATION.md` §manual, `PHASE_9_ACCEPTANCE_REPORT.md`.
