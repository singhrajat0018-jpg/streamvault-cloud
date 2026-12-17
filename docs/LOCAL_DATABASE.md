# LOCAL_DATABASE — SQLite, migrations, secrets, ProgramData (Phase 2)

Phase 2 deliverable for the Windows Service–first (PC-powered) edition.
Cloud edition behavior is unchanged unless `STREAMVAULT_PROFILE=local-pc`.

## Profiles (`app/core/config.py: resolved_profile`)

| Profile | Selected by | Database | Redis | Storage |
|---|---|---|---|---|
| `cloud` | `env=production` or `PROFILE=cloud` | PostgreSQL required (existing fail-fast unchanged) | as configured | as configured |
| `development` | default elsewhere | SQLite dev default (existing behavior) | optional | local default |
| `local-pc` | `STREAMVAULT_PROFILE=local-pc` | **SQLite required** | **must be unset** (in-process broker) | **must be `local`** |

`validate_for_local()` additionally forbids `FAKE_FFMPEG=1` and bare
(non-absolute) FFmpeg/FFprobe names in `local-pc`. Hetzner scale-out is
dormant locally: `capacity.maybe_request_scaleout` returns `None` in this
profile, so no cloud machines are ever requested from a PC install.

## SQLite hardening (`app/core/database.py`)

Every SQLite connection gets, via engine event listeners:
`journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000`,
`synchronous=NORMAL`. File databases use `NullPool` (no stale pooled
connections across threads; the single service process is the only writer,
WAL + busy-timeout + `write_with_retry()` absorb transient `database is
locked` from supervisor callback threads). In-memory DBs use `StaticPool`.
PostgreSQL pooling is unchanged.

Enabling FK enforcement exposed (and Phase 2 fixed) two latent bugs:
stream deletion orphaned worker/event/schedule rows (`api/routes.py`
delete now removes dependents explicitly; media/playlists are never
deleted), and system events stored `stream_id=""` against a nullable FK
(`events.record_event` now stores NULL for system-wide events).

`integrity_check()` runs `PRAGMA integrity_check` + `foreign_key_check`
and is executed after every migration startup.

## Alembic startup (no more bare `create_all`)

`init_db()` → `run_migrations()`:
1. If the SQLite file exists and is non-empty: online-backup snapshot to
   `<data-root>/backups/pre-migration-<ts>.db` (sqlite3 backup API).
2. Alembic `upgrade head` (0001 builds fresh schema via `create_all`;
   0002 and 0003 are object-level idempotent — 0003 was hardened in
   Phase 2 so mid-era databases stamped at 0002 gain the columns/tables
   instead of being skipped by an early return).
3. Integrity check (fails startup if not `ok`).

Rollback procedure: `alembic downgrade 0002` (or `command.downgrade`),
then re-run `init_db()` to re-upgrade; stream rows survive the cycle
(tested). Pre-upgrade backups are the belt-and-braces restore path.
Existing databases are never deleted or overwritten.

## ProgramData layout (`app/core/paths.py`)

`STREAMVAULT_DATA_ROOT` env override, else `C:\ProgramData\StreamVault`
on Windows (`%ProgramData%`), else `./data` for non-Windows dev.
`LocalPaths.ensure()` creates idempotently:

```
database/streamvault.db   media/videos/ (storage root; keys <user>/<uuid>.<ext>)
media/playlists/ media/thumbnails/ media/temporary/   streams/
logs/ backups/ config/ secrets/ runtime/
```

User data never lives in the install directory. The storage singleton is
re-pointed at `<data-root>/media/videos` by local-runtime init (cloud/dev
roots unchanged). No user media is ever auto-deleted by cleanup paths.

## Local secrets (`app/core/secrets_store.py`, `core/local_runtime.py`)

First local start generates, under `<data-root>/secrets/` (create-if-missing,
**never regenerated** — rotation would orphan stored stream keys):
`app_secret.key` (JWT signing, 96 hex chars), `encryption.key` (Fernet),
`local_auth.key` (loopback IPC secret for Phase 8; generated now, used later).

Protection, honestly layered: (1) NTFS ACLs set by installer/service
provisioning (Phase 3/10) are the primary guard; (2) on Windows the files
are DPAPI-wrapped **`CRYPTPROTECT_LOCAL_MACHINE`** — deliberately *not*
user-scope, because user-scope DPAPI cannot be read by the future
`NT SERVICE\StreamVault` identity, whereas machine-scope can. Tradeoff:
machine-scope DPAPI defeats offline file exfiltration to another machine,
not a malicious local process (ACLs cover that). `STREAMVAULT_SECRET_DPAPI=0`
disables wrapping (dev). Secrets are never logged, never in argv, never in
API responses; `security.py` uses a lazy Fernet so locally-applied keys take
effect without restart-order hacks. ACL *enforcement* verification is a
Phase 3/10 installer test — not claimed here.

## FFmpeg path configuration

`resolve_binary()` order: explicit absolute path → `STREAMVAULT_TOOLS_DIR`
(installer bundle location, Phase 10) → PATH (dev/cloud only). It
deliberately never consults user-profile locations (e.g. `imageio-ffmpeg`
in `%LOCALAPPDATA%`), which a service account cannot rely on. **No bundled
FFmpeg exists yet** — the installer (Phase 10) supplies
`<install>\tools\ffmpeg.exe` + `ffprobe.exe`; until then `local-pc`
requires the operator/service config to point at absolute paths.
Dev machines keep the existing PATH/`FAKE_FFMPEG` behavior in the
`development` profile.

## Phase 2 acceptance evidence (executed 2026-12-17)

- Full suite: `python -m pytest tests -q` → **60 passed** (47 baseline
  preserved + 13 new in `tests/test_local_runtime.py`): WAL/FK/busy-timeout
  pragmas, FK enforcement, fresh migration to head `0003`, data preservation
  across re-init + pre-migration backup, mid-era (stamped 0002) convergence,
  downgrade→upgrade rollback preserving streams, ProgramData tree creation,
  binary resolution rules, **real DPAPI protect/unprotect roundtrip on this
  Windows machine** (machine-scope, executed — not simulated), secret
  persistence (never regenerated), local-pc validation, lazy-Fernet key
  application, and end-to-end `init_local_runtime()` against a temp data root.
- Real-process smoke (not a unit test): launched `python -m app.run_dev`
  with `STREAMVAULT_PROFILE=local-pc`, a temp `STREAMVAULT_DATA_ROOT`, and
  absolute FFmpeg paths, **no PostgreSQL/Redis/S3 configured** →
  `GET /health` 200, data tree + migrated DB + 3 secret files created.
- NOT EXECUTED in Phase 2 (by scope): Windows service install/start (Phase 3
  spike), NTFS ACL enforcement checks, recovery after actual Windows reboot,
  installer bundling of FFmpeg.

## Known limitations

- `write_with_retry` exists for new call sites; older supervisor commit
  paths still rely on WAL/busy-timeout tolerance (unchanged threading model
  until the Phase 3 service owns the process single-threadedly by design).
- The `local-pc` profile still runs the API via uvicorn `run_dev` (loopback)
  until Phase 3 puts it under SCM; binding enforcement is Phase 3/8 work.
- In-memory SQLite pragma `journal_mode=WAL` is a no-op by definition;
  file-backed local DBs (the real profile) are WAL.
