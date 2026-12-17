# Altare Migration — Repository Audit

Target: **one pre-recorded YouTube livestream running continuously on Altare (external Docker host), independent of the user's Windows PC.** No Altare SDK/API integration is assumed; Altare runs a standard Docker image and the app speaks its normal authenticated HTTP API. Audit date basis: current working tree (65/65 tests pass; note the tree contains uncommitted Phase-2 `local-pc` profile work — see G10).

## Reusable, cloud-compatible components (verified by inspection + tests)
| Component | Evidence | Altare reuse |
|---|---|---|
| Runtime profiles `local-pc \| cloud \| development` (`core/config.py:67-77`, `resolved_profile()`) | Explicit `STREAMVAULT_PROFILE` wins; production⇒cloud; `init_local_runtime()` no-ops outside local-pc | Add `altare-cloud` profile value alongside existing ones; local-pc/Windows paths untouched |
| Worker self-registration + capacity placement (`worker_main.py:27`, `services/capacity.ensure_local_server`, supervisor placement) | Worker registers host as a CloudServer, heartbeats each tick; API in production is pure control-plane (`register_self=False`) and places streams | The in-container `worker_main` registers the Altare host automatically — no Altare-specific code needed |
| Three process roles already separated | `app.main` (API), `app.worker_main` (publisher+supervisor), `app.scheduler_main` (desired-state writer only) | One container entrypoint runs all three; API embedded-worker stays OFF |
| Supervisor: leases+fencing, reconcile, stall watchdog, restart budget, fallback (`services/supervisor.py`) | 65-test suite incl. kill/recovery/reconcile | Unchanged |
| DB bootstrap: Alembic `upgrade head` on startup, pre-migration SQLite backup, WAL+busy_timeout for SQLite (`core/database.py`) | `init_db()` in both API lifespan and worker_main; multi-process SQLite contention handled | Unchanged; DB file lives on the persistent volume |
| Storage abstraction (local root configurable via `STREAMVAULT_LOCAL_STORAGE_DIR`, `storage.reconfigure`) | `services/storage.py`; worker materializes from local root | Point root at `/data/media` via env |
| FFmpeg worker image with real ffmpeg+ffprobe, build-time codec/protocol assertions (`infrastructure/docker/Dockerfile.worker`) | Multi-stage, non-root (uid 10002), healthcheck | Base pattern for the unified Altare image |
| Health endpoint `GET /health`; FFmpeg diag `GET /health/ffmpeg` | `api/routes.py` | Container healthcheck / Altare health probe reuse |
| Desktop API base URL configurable (Settings) | `desktop/src/services/api.ts:getBase()` | Point desktop at the Altare HTTPS URL; zero desktop changes |

## Gaps to close (implementation detail in ALTARE_MIGRATION_PLAN.md)
| # | Gap | Severity for Altare |
|---|---|---|
| G1 | **Assigned port ignored**: cloud path hardcodes 8000 (`run_dev.py:3` loopback:8000; Dockerfiles `8000`). Only the Windows-service runner reads `STREAMVAULT_API_PORT`. Platforms like Altare inject `PORT`. | **Blocker** — entrypoint must bind `0.0.0.0:${PORT}` |
| G2 | **Production validation rejects SQLite** (`config.py:115`), but a single-stream Altare container's persistent volume (/data) is the natural home for the existing WAL-mode SQLite. Postgres would need an external service Altare may not provide in this scope. | **Blocker** — needs a scoped `altare-cloud` exception (SQLite only under `/data`, secrets still mandatory) |
| G3 | **Two images today**; the API image has no FFmpeg (correct for compose), so it cannot publish. Altare single-container deployment needs one unified image (worker runtime + API). | High |
| G4 | **No single-container process supervision**: nothing starts api+worker+scheduler together or propagates SIGTERM to children. | High — entrypoint design required |
| G5 | **Relative data defaults** (`./streamvault.db`, `./data/media`, `./backups`) land in the ephemeral container layer. | High — env-pin all three under `/data` in the image; pre-migration backups already default beside the DB file (`database.py:102` ⇒ `/data/backups`) |
| G6 | **No CI/image publishing**: no `.github/` exists. GHCR workflow to add (dynamic owner from `github.repository_owner`, no hardcoded names). | Medium |
| G7 | **CORS**: production validation rejects `*`; the Electron desktop (file origin) typically needs a permissive origin. Decision needed: allow `*` for the altare-cloud profile with Bearer auth (no cookies are used) vs. restrict to the Altare URL. | Medium — flagged as explicit decision in the plan |
| G8 | Redis optional already: broker falls back in-process when `STREAMVAULT_REDIS_URL` unset (single container ⇒ correct). | OK, document |
| G9 | Volume ownership: non-root uid 10002 needs a writable `/data` mount; entrypoint must mkdir + best-effort chown (plan uses root-start→chown→`runuser` drop, or platform-writable volume). | Medium |
| G10 | **Tree hygiene**: substantial uncommitted Phase-2 local-pc work in the working tree (profiles, Windows service `service_main.py`/`service_core.py`, `bootstrap_local.py`). Altare work must land on a committed, green base. | Medium — Plan step 0 |

## Windows/local runtimes to preserve (explicitly out of scope)
`backend/app/run_dev.py` (loopback dev), `service_main.py`/`service_core.py` (Windows Service), `core/paths.py`+`secrets_store.py` (ProgramData), `bootstrap_local.py`, `streaming/source_bridge` (dshow capture), desktop app. The Altare profile must not alter their defaults or behaviour; the full test suite (incl. local-pc profile tests) is the regression gate.

## Altare assumptions (to confirm at deploy time, not coded against)
A1. Altare injects **`PORT`** (standard platform convention) and expects binding `0.0.0.0:$PORT`. Plan supports `PORT` with fallback `STREAMVAULT_API_PORT`, default 8000 — verify in Altare's dashboard/docs when creating the service.
A2. Persistent volume can be mounted at `/data`.
A3. The image is pulled from GHCR (public or with registry credentials configured in Altare).
No proprietary API calls are made from the application in any case.
