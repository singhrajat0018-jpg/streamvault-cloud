# STREAMVAULT — Windows Service–First (PC-Powered) Architecture

## Phase 1 deliverable: repository audit + migration plan

**Status: PHASE 1 ONLY.** This document records the audit of the existing
repository and the migration plan to a PC-powered, Windows Service–based
edition. **No source files were modified during Phase 1.** Implementation
begins at Phase 2 after approval of this plan (in particular the two flagged
decisions: service host technology and local IPC/auth design).

Baseline verified by execution during this audit (2026-12-17, this machine):

```
cd backend && python -m pytest tests -q     →  47 passed
python -c "import win32service"             →  pywin32 present in dev env
where ffmpeg                                →  NOT on PATH (see finding F7)
sc.exe query StreamVault                    →  service does not exist (1060)
```

---

## 1. Current architecture (as verified in code)

```
Electron (React renderer, main.cjs = window only)
   │  fetch + JWT in localStorage, WS token in query string
   ▼
FastAPI app (app/main.py)
   ├─ embedded mode (STREAMVAULT_EMBEDDED_WORKER=1, dev default):
   │     supervisor.start_background() + scheduler loop IN the API process
   ├─ production cloud mode (EMBEDDED_WORKER=0, env=production):
   │     API = control plane only (register_self=False, place_only);
   │     worker_main.py and scheduler_main.py are separate processes
   ▼
Supervisor (app/services/supervisor.py)
   ├─ DB leases + fencing epochs, tick reconciliation (5 s), stall watchdog
   ├─ placement via app/services/capacity.py (CloudServer registry, queue FIFO)
   ├─ restart budget + exponential backoff, auth-failure terminal FAILED
   └─ FFmpegWorker per stream (app/streaming/worker.py)
         └─ subprocess argv array, stderr \r/\n stats reader, per-stream logs
   ▼
PostgreSQL (production) / SQLite (dev default) · Redis pub/sub OR in-process broker
Media: S3 (production .env) or local dir (code default) via app/services/storage.py
Live capture: streaming/source_bridge/bridge.py → cloud RTMP gateway (nginx-rtmp)
```

The important discovery: **the existing embedded mode is already the embryo
of the target architecture.** With `EMBEDDED_WORKER=1`, one Python process
runs API + scheduler thread + supervisor thread and owns all FFmpeg children —
exactly the shape of the Windows service. The migration formalizes that mode
as the *only* local-edition topology, hardens it, and gates off the cloud
multi-process assumptions instead of rewriting the engine.

## 2. Cloud-dependency inventory

| Dependency | Currently | Local edition disposition |
|---|---|---|
| PostgreSQL | Mandatory in `env=production` (`validate_for_production` rejects SQLite, config.py:94) | **Remove requirement**: local profile uses SQLite WAL (§6). Keep Postgres code path for the cloud edition only. |
| Redis | Optional already (in-process broker fallback, `core/broker.py`) | Drop from local runtime; in-process broker only. |
| S3/object storage | Production `.env` selects it; code default is local dir (`storage.py`) | Local filesystem under `C:\ProgramData\StreamVault\media` becomes the only backend (§7). S3 code stays dormant. |
| Hetzner provisioning (`core/cloud.py`, routes `/cloud/*`) | Gated by env (501 when not selected) | Disabled/hidden in local profile; no paid provisioning, no scale-out requests for machines. |
| Multi-server placement (`capacity.py` CloudServer registry) | Best-fit across registered hosts | **Reuse as-is** with exactly one registered host: this PC (the service registers itself). ScaleRequests/provisioning calls gated off locally. |
| Docker/compose, nginx proxy, Prometheus | Cloud deployment | Not used locally. |
| Separate `worker_main` / `scheduler_main` processes | Production cloud topology | Superseded locally by the single service process (both loops run as service threads). Files remain for the cloud edition. |
| JWT user auth + Fernet credentials | Working, tested | **Preserve.** Add a machine-local secret layer on top (§8). |

## 3. Reusable modules (preserve / adapt — do not duplicate)

| Module | Verdict |
|---|---|
| `streaming/worker.py` FFmpegWorker + argv builder + stats parser | Preserve. Gaps: no Windows Job Object, PID-only identity (F4). |
| `streaming/playlist_engine.py` + concat-loop build | Preserve with gaps: no persisted position, playlist-level repeat-one unimplemented (F5). |
| `streaming/state_machine.py` | Preserve. OUTPUT_* states already distinguished from INGESTING/YOUTUBE_LIVE. |
| `services/supervisor.py` (leases, fencing, tick, stall watchdog, restart budget, fallback switch) | Preserve — this becomes the service's Worker Manager core. Gaps: `_reap_stale_pid` kills by bare PID (F4); `os.kill(SIGTERM)` on Windows is TerminateProcess, not graceful (F4). |
| `services/scheduler.py` (desired-state only) | Preserve; runs as a service thread. |
| `services/capacity.py` (profiles, reservations, queue) | Preserve; recalibrate profiles on the target PC (existing measured defaults are a starting point, §12 of spec). |
| `services/probe.py`, `services/backup.py`, `services/events.py`, `services/benchmark.py` | Preserve. Backup already has a SQLite online-backup path. |
| `streaming/source_bridge/bridge.py` | Preserve as the seed of the Mode B interactive agent; its cloud-gateway push target must change (F6). |
| `api/routes.py` (~75 endpoints) | Preserve. Add thin `/service/*`, `/system/diagnostics`, `/media/import` (F8); hide cloud endpoints in local profile. |
| `models` (UUID ids, desired_state, leases, reservations, schedules, audit) | Preserve. Add process-identity columns (F4) via a new migration. |
| Migrations 0001–0003 + Alembic env | Preserve. `init_db()` currently uses `create_all` and bypasses the version table — service startup must run Alembic properly (F3). |
| Tests (47) | Preserve as regression gate for every phase. |

## 4. Findings: gaps vs the Windows-service target

- **F1 — No service host exists.** `worker_main.py` is a console process with
  `signal.SIGTERM` handlers (POSIX semantics; on Windows SIGTERM is only
  delivered via console events a Session-0 service never gets). No SCM
  registration, status reporting, power/shutdown events, or recovery config.
- **F2 — Production config forbids the local topology.** `env=production`
  rejects SQLite, requires embedded worker OFF, and requires non-wildcard
  CORS. The local edition needs its own validated profile (`env=local-pc`)
  rather than weakening production checks.
- **F3 — SQLite is a dev fallback, not a hardened store.** No WAL, no
  `foreign_keys` pragma, no `busy_timeout`; default SQLAlchemy pooling is
  wrong for a file DB written by supervisor callback threads; `create_all`
  substitutes for migrations; no integrity check or pre-upgrade backup.
- **F4 — Process identity is a bare PID.** `StreamingWorker` stores
  `process_pid` + host string only. `_reap_stale_pid` can therefore kill a
  *recycled* PID belonging to another app. No exe path, no process creation
  time, no Job Object; children are not tied to the supervisor's lifetime.
- **F5 — Playlist resume semantics.** Concat-loop always restarts from the
  head; `current_media_id` is never checkpointed; `Playlist.repeat_item_id`
  is stored but the engine never implements repeat-one.
- **F6 — Live capture assumes a cloud gateway.** The bridge pushes RTMP to a
  separate gateway host; the supervisor's live mode reads a URL. There is no
  Session-1 agent lifecycle, no service↔agent IPC, and screen capture relies
  on a virtual DirectShow device that stock FFmpeg builds don't include.
- **F7 — FFmpeg discovery is PATH-based.** `ffmpeg` is not on PATH on this
  machine; tests pass via `imageio-ffmpeg`'s bundled binary in the *user
  profile* — unusable by a service account and absent ffprobe. The installer
  must ship validated absolute-path ffmpeg **and** ffprobe.
- **F8 — Missing local endpoints**: `/service/status`, `/system/diagnostics`,
  `/media/import`, `/streams/{id}/logs` (events endpoint exists and can back it).
- **F9 — Local API security is dev-shaped.** `run_dev` binds 127.0.0.1, but
  nothing enforces loopback in the app itself; CORS defaults to `*` with
  credentials; WS auth uses a query-string token (logged by proxies);
  the desktop stores the JWT in localStorage and can be pointed at any URL.
  "Localhost" alone must not be treated as authenticated.
- **F10 — Secrets are env-derived.** Fernet key falls back to a
  secret-derived dev key; there is no generated, ACL-protected local secret
  store, and no first-run provisioning story for a service identity.
- **F11 — No power management.** Nothing handles sleep/hibernate/resume or
  `SetThreadExecutionState`; a sleeping PC silently stalls every stream
  (the stall watchdog will recycle workers on resume — acceptable, but must
  be a conscious, documented behavior).
- **F12 — Installer is desktop-only.** electron-builder NSIS installs the UI;
  it creates no ProgramData tree, ACLs, service, recovery config, or bundled
  FFmpeg, and the uninstaller story for data preservation is undefined.

## 5. Target architecture (local edition)

```
Electron dashboard (renderer) ──IPC── Electron main (holds local secret)
        │                                    │ authenticated loopback HTTP
        ▼                                    ▼
┌──────────────── STREAMVAULT SERVICE (Session 0) ─────────────────┐
│ Service host (SCM): lifecycle, power events, structured logging  │
│  ├─ Local API host (FastAPI, 127.0.0.1 only, local-secret + JWT) │
│  ├─ Scheduler thread        ├─ Supervisor / Worker Manager       │
│  ├─ Resource Monitor        ├─ Recovery Manager (boot reconcile) │
│  ├─ Health Monitor          └─ Event Logger                      │
│ SQLite (WAL) · Media (ProgramData) · Secrets (ACL'd) · Backups   │
│ FFmpegWorker ×N  (Job Object children, identity-validated) ──RTMPS──▶ YouTube
└──────────────────────────────────────────────────────────────────┘
        ▲ secure local IPC (named pipe, signed heartbeat)
Interactive Capture Agent (Session 1, user logon)
   └─ camera/screen/mic via agent-local FFmpeg → reports frames/heartbeat
```

## 6. Key decisions (recommendations — approval requested)

1. **Service host: pywin32 native service** (`win32serviceutil.ServiceFramework`),
   with the service core written transport-agnostically so it also runs in a
   plain console for tests/dev. Rationale: true SCM status reporting,
   `SERVICE_CONTROL_SHUTDOWN`/power-event handling, and recovery actions need
   it; pywin32 is present in this environment (verified) and will be pinned
   into the shipped runtime. **Phase 3 gate:** a spike must prove
   install → start → status → stop → uninstall on this machine before the
   full host is built on it. Fallback if the spike fails: WinSW wrapper
   hosting `pythonw -m app.service_main` (documented, less native).
2. **Service identity: virtual account `NT SERVICE\StreamVault`** — no
   password to manage, least privilege, per-service profile. ACLs grant it
   read/execute on the install dir and modify only under
   `C:\ProgramData\StreamVault`. Never LocalSystem. (Fallback: LocalService.)
3. **IPC/auth: authenticated loopback HTTP + machine secret.** The service
   generates a 256-bit local secret at first run into
   `ProgramData\StreamVault\secrets\local-auth.key` (ACL: service + the
   interactive user). Electron *main* reads it and proxies renderer API calls
   via IPC, attaching the secret header; the renderer never sees it. Existing
   JWT user auth remains on top for accounts/roles. Host/Origin validation
   middleware rejects non-loopback hosts. Named pipes remain a documented
   Phase 6 option for the capture agent only.
4. **Database: one service process owns SQLite** (WAL, FK on, busy_timeout,
   NullPool, Alembic `upgrade head` at startup after a backup + integrity
   check). No second writer process exists in the local topology.
5. **Process supervision: Windows Job Object** (`KILL_ON_JOB_CLOSE`) around
   all FFmpeg children + persisted exe-path/creation-time identity validated
   before any terminate/attach. Intentional service stop terminates workers
   gracefully-first (terminate → wait → force), then closes the job.
6. **Live capture (Mode B)**: a Session-1 agent (autostarted at user logon,
   supervised by heartbeat over loopback with the local secret — named-pipe
   transport decided in the Phase 6 spike). The agent owns capture FFmpeg in
   the interactive session and reports frames; the service applies fallback
   playlists exactly as today. Screen capture via `gdigrab` (stock FFmpeg),
   camera/mic via `dshow`. No claim is made after logout/shutdown.

## 7. Migration plan (Phases 2–10, each with exit gate)

- **Phase 2 — Local runtime.** `local-pc` settings profile (SQLite default,
  local storage default, loopback bind, CORS locked); ProgramData path
  resolution (`STREAMVAULT_DATA_ROOT`, default `C:\ProgramData\StreamVault`);
  hardened SQLite engine (WAL/FK/busy_timeout/NullPool + retry-on-locked);
  generated local secrets (JWT secret falls back to stored key in local
  profile only; Fernet key persisted, never dev-derived); Alembic-driven
  startup with pre-upgrade backup + `PRAGMA integrity_check`.
  *Gate:* existing 47 tests still pass against SQLite; fresh-DB and
  upgraded-DB boots both succeed; integrity check green.
- **Phase 3 — Windows service host.** pywin32 `StreamVaultService`
  (auto + delayed-auto start, recovery actions: restart after 1/2/5 min,
  failure-actions reset period), structured file logging under
  `ProgramData\logs`, graceful stop (stop scheduler → terminate workers →
  close job → stop API), install/uninstall scripts (run elevated, virtual
  account, ACLs). *Gate:* spike installs, starts at boot-time semantics,
  reports status, stops cleanly, uninstalls; health endpoint answers.
- **Phase 4 — Process supervision.** Job Objects; `process_exe`,
  `process_created_at`, boot-instance id columns (migration 0004);
  identity-validated terminate (never bare-PID kill; never other apps'
  FFmpeg); persisted restart history/budget already present — surface it.
  *Gate:* unit tests for PID-reuse refusal; integration: kill worker →
  identity-checked recovery, no duplicates, foreign FFmpeg untouched.
- **Phase 5 — Streaming integration.** Absolute-path FFmpeg/FFprobe
  validation at service start (fail health, never fake in local profile);
  playlist position checkpointing + repeat-one; missing/invalid media
  classification at reconcile; keep LIVE = frames + positive bitrate.
  *Gate:* lifecycle suite green with real FFmpeg binary from the install dir.
- **Phase 6 — Live capture agent.** Session-1 agent lifecycle (logon start,
  service heartbeat supervision, fallback on loss), gdigrab/dshow capture,
  documented limitations. *Gate:* simulated agent + one real device capture
  if hardware permits; fallback switch test green.
- **Phase 7 — Resource manager.** Reuse `capacity.py` unchanged in logic:
  single-host placement, live CPU/RAM sampling (Windows counters), encoder
  enumeration (`ffmpeg -encoders`: libx264 vs nvenc/qsv/amf where present),
  queue-with-reason. Gate cloud scale-out calls off in local profile.
  *Gate:* multi-stream tests green; oversized stream queues with reason.
- **Phase 8 — Desktop integration.** Electron main-process API proxy with
  local secret; service status panel + disconnected state (no crash);
  `/service/status`, `/system/diagnostics`, `/media/import` endpoints;
  relabel Cloud UI → local infrastructure. *Gate:* dashboard builds;
  closing Electron mid-stream leaves worker PIDs untouched (measured).
- **Phase 9 — Windows recovery & power.** Boot recovery sequence per spec
  §13 (lock → inspect identities → reconcile → validate → place → start);
  SCM recovery config; power-event handling + optional
  "prevent sleep while streaming" via `SetThreadExecutionState`.
  *Gate:* simulated crash-restart recovery test; real reboot test recorded
  as executed or NOT EXECUTED — never claimed without doing it.
- **Phase 10 — Packaging & acceptance.** Extend NSIS installer: binaries +
  FFmpeg/FFprobe, ProgramData + ACLs, DB init, service install/start,
  health verification, dashboard launch; upgrade-preserving;
  uninstaller preserves data unless explicitly requested; SmartScreen note
  (unsigned). Acceptance matrix per spec §17 with PASS/FAIL/NOT EXECUTED/
  PARTIAL/SIMULATED classification; 24-hour soak only if actually run.

Documentation (§19 of the spec) lands phase-by-phase:
`PC_ARCHITECTURE.md` (this file), then `WINDOWS_SERVICE.md`,
`LOCAL_DATABASE.md`, `LOCAL_MEDIA_STORAGE.md`,
`FFMPEG_PROCESS_SUPERVISION.md`, `WINDOWS_RECOVERY.md`,
`LIVE_CAPTURE_AGENT.md`, `LOCAL_SECURITY.md`, `WINDOWS_INSTALLATION.md`,
`PC_CAPACITY_BENCHMARK.md`, `PC_ACCEPTANCE_TESTS.md`, plus README rework.

## 8. Risks & open questions

- **pywin32 packaging** (frozen/embedded runtime) is the main unknown —
  mitigated by the Phase 3 spike gate before bulk work.
- **Virtual-account ACLs** on existing dev machines (ProgramData creation
  needs elevation) — installer scripts must be idempotent and runnable
  standalone for testing.
- **Hardware encoders** vary wildly; defaults stay libx264 until benchmarked
  on the target PC (Phase 7), per spec §12.
- **YouTube/real-boot/24h-soak acceptance** can only be claimed when run;
  this machine currently has no YouTube credentials configured, and a real
  Windows restart test is disruptive — both are scheduled explicitly in
  Phase 10, not assumed.
- Cloud edition code remains in-tree but dormant locally; removing it is
  explicitly **not** planned (spec rule: don't delete working features).

## 9. Phase 1 exit statement

Audit complete. No source files modified. Baseline: **47 tests pass**.
Awaiting approval to proceed to **Phase 2 (Local Runtime)**, including the
§6 decisions (pywin32-native service with spike gate; virtual service
account; loopback HTTP + Electron-main-held local secret).
