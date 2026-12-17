# PHASE 9A — Production Audit (existing codebase, verified by inspection + execution)

Baseline: commit `c91bf17`. Existing tests 22/22 (fake-FFmpeg lifecycle). Environment at audit time: **no Docker, no FFmpeg/ffprobe, no Hetzner/Google credentials** on the dev machine. A real FFmpeg 9.0.2 binary (libx264, aac, rtmp/rtmps protocols) was subsequently obtained via `imageio-ffmpeg` for Phase 9D.

## Working (preserve)
Auth (PBKDF2/JWT), Fernet credential encryption + scrubbing, argv-array FFmpeg spawn, playlist concat-loop, DB leases/reconciliation (single supervisor), scheduler persistence, fallback switching, WebSocket channels, desktop UI + installer build, Alembic.

## Findings

### CRITICAL
| # | Finding | Evidence |
|---|---|---|
| C1 | **Dev secret fallback in production**: Fernet key derived from `secret_key`, whose default is a hardcoded string. A deploy forgetting env vars silently encrypts YouTube keys with a known-derived key. | `core/config.py:11,34-39` |
| C2 | **Fake FFmpeg can run in production**: nothing rejects `STREAMVAULT_FAKE_FFMPEG=1` with `ENV=production`. | `config.py:22`, `worker.py:28` |
| C3 | **Duplicate-publisher risk**: API lifespan defaults embedded supervisor ON; compose also runs `worker-a`. Both default to same `worker_id` (`worker-local-1`), and lease-acquire permits same-host takeover — two supervisors can each spawn FFmpeg for one stream. | `main.py` lifespan, `supervisor.acquire_lease`, compose |
| C4 | **Unbounded restart loop**: supervisor restarts forever (delay capped 60 s). A rejected YouTube key loops forever, burning egress and never surfacing a terminal `FAILED`. | `supervisor.on_exit` |
| C5 | **stderr reader may stall on real FFmpeg**: iteration over `proc.stderr` waits for `\n`; FFmpeg progress updates are `\r`-separated. Fake stub emits `\n`, so tests passed while real output could block. | `worker.py:78` |
| C6 | **Orphaned FFmpeg on supervisor death**: Popen children aren't tied to parent; a crashed supervisor leaves a publisher running while the new one starts a second. | `worker.py:67`, supervisor |

### HIGH
| # | Finding |
|---|---|
| H1 | LIVE decided on a single `frames>0` sample — no positive-bitrate, sustained-progress, stall, or zero-frame checks; no OUTPUT_* sub-states. |
| H2 | No YouTube broadcast lifecycle: OAuth endpoints return 501; no `RTMPS_*`/`YOUTUBE_*` states, no ingest-vs-public distinction in DTO. |
| H3 | Docker: root containers, floating tags (`tiangolo/nginx-rtmp:latest`), no restart policies/healthchecks (api/worker/redis/scheduler), no resource/log limits; API port published bypassing the proxy; proxy crashes if certs volume empty. |
| H4 | CORS defaults `*` with `allow_credentials=True`. No security-headers middleware. WS token in query string (proxy logs). |
| H5 | Whole-upload RAM buffering (`await file.read()` / `req.body()`) despite 2 GB plan limit — OOM vector. |
| H6 | Hetzner provider is a capacity stub only: no provisioning, firewall, SSH/Docker bootstrap, rollback, or cost gate. `provision.sh` is manual checks. |
| H7 | No backups/DR, no alerts, no `/metrics`, no CPU/RAM/disk alerting. In-memory rate limiting resets per process. |
| H8 | Worker/scheduler processes ignore SIGTERM (loops run; children orphaned on stop). Scheduler creates a second Supervisor instance that can race the worker. |
| H9 | RTMP input port 1935 published host-wide with no auth/firewall story in compose. |

### MEDIUM
- JWT: no revocation/rotation ceremony; access token 60 min; secret-length not enforced.
- Lease has no fencing epoch — a partitioned old owner isn't provably fenced.
- `_set_state` force-sets states, bypassing the state machine on recovery paths (documented in code, but weakens guarantees).
- `probe_media` silently marks files ready when ffprobe missing (dev-only path, but no env gate).
- nginx-rtmp image unmaintained upstream; desktop token in localStorage; installer unsigned + default icon (disclosed).
- Alembic downgrade drops all tables (acceptable pre-prod, dangerous later).

### LOW
- `InsecureKeyLength` warning under short test secrets; rate-limit middleware duplicates route-level limiter; no `author`/icon in desktop package; `requirements.txt` ranges unpinned.

## Phase 9 remediation map
C1/C2 → production fail-fast config validation. C3 → embedded supervisor OFF in production, per-host worker IDs (hostname), tick-level desired-state reconciliation owned by workers only. C4/H1 → restart budget + cooldown + auth-failure terminal state + stall watchdog + OUTPUT_* states. C5 → chunk reader splitting `\r`/`\n`, proven against real FFmpeg. C6 → same-host stale-PID reaping on reconcile + SIGTERM handling. H2 → real YouTube service (OAuth exchange/refresh, broadcast CRUD/bind/status) with explicit unverified-ingest labelling. H3 → hardened Dockerfiles/compose. H5 → streamed uploads. H6 → Hetzner provisioning service with cost confirmation gate (never creates paid resources without explicit confirmation). H7 → backup service, alerts engine, Prometheus `/metrics`. Desktop icon + rebuilt installer.
