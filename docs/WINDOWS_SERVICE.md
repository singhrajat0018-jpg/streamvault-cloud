# WINDOWS_SERVICE — Native pywin32 service (Phase 3)

## Decision
Native **pywin32** `ServiceFramework` (approved Phase 1/2). WinSW is the
documented fallback if the spike had failed. Service account:
**`NT SERVICE\StreamVault`** (virtual account, no password) — never
LocalSystem. Start mode: **delayed automatic**. SCM recovery actions:
restart after 60 s / 120 s / 300 s, reset failure count after 24 h
(`sc failure ... reset= 86400 actions= restart/60000/restart/120000/restart/300000`).

## Components
| File | Role |
|---|---|
| `backend/app/service_main.py` | SCM entry: reads `<data>\config\service.json` before importing `app.*`, injects env, hosts `StreamVaultService` (SvcDoRun/SvcStop/SvcShutdown → `ReportServiceStatus` START_PENDING→RUNNING→STOP_PENDING→STOPPED, Event Log messages). `--console` runs the same core in foreground. |
| `backend/app/service_core.py` | Transport-agnostic core: local-runtime init → Alembic migrations → singleton Supervisor background thread (reconcile first) → scheduler thread → uvicorn thread bound to **127.0.0.1 only**. Graceful stop: stop supervisor + workers, `should_exit` uvicorn, join threads. Status mirrored to `<data>\runtime\service-status.json` and `GET /service/status`. |
| `backend/app/bootstrap_local.py` | Installer helper: ProgramData tree + secrets + ACLs + `service.json`. Idempotent, never regenerates secrets, prints no secret values. |
| `backend/app/core/windows_acl.py` | icacls grants: `NT SERVICE\StreamVault` Modify on the tree; SYSTEM/Administrators Full; `Users` Read on `media\` and on `secrets\local_auth.key` only (Electron main, Phase 8). App/encryption keys get **no** Users grant. |
| `infrastructure/windows/install-service.ps1` | Elevated install: replace existing → `sc create` FIRST (virtual account only resolves after creation) → virtual-account config → registry `Environment` (PYTHONPATH, local-pc profile, storage) → bootstrap (ACLs/secrets) → start → loopback health poll. |
| `infrastructure/windows/uninstall-service.ps1` | Elevated uninstall: stop + delete service; **data preserved by default**; deletion requires `-RemoveData` **and** `-ConfirmDataRemoval`. |

Service process environment is set in
`HKLM\SYSTEM\CurrentControlSet\Services\StreamVault\Environment`
(MultiString) by the installer — never relies on the interactive user's
cwd, PATH, or profile env.

## Spike evidence (SCM install/start/stop/uninstall)
<!-- SPIKE_RESULTS: filled from the executed spike run -->
Pending execution at time of writing; results appended below after the run.

## Technical debt register
- **TD-1 (Phase 2 carry-over): SQLite write-retry audit.** `write_with_retry`
  exists in `core/database.py`, but older supervisor callback commit paths
  still rely on WAL + busy_timeout tolerance rather than the retry helper.
  Must be addressed (every threaded commit site audited) before production
  acceptance. Tracked here; not a Phase 3 blocker, no silent claim.
- **TD-2:** Graceful FFmpeg termination on Windows is `terminate()` (no
  POSIX SIGTERM semantics for a Session-0 child). Better graceful stop
  (console control events / Job Object close ordering) is Phase 4
  process-supervision work; Phase 3 does not claim recovery across
  service termination.

## Known limitations (Phase 3)
- The spike runs from a dev Python layout using `-SpikeDevAcl` (RX grants
  on the Python home chain). Production runtime under Program Files is
  Phase 10 packaging; until then the virtual account cannot read a
  user-profile interpreter without that explicit dev grant.
- Electron independence: the service process is fully independent of
  Electron by construction (no Electron process existed during the spike);
  the literal dashboard-close-mid-stream acceptance test is Phase 8/10.
- No FFmpeg recovery-across-service-termination claims (Phase 4 boundary).
