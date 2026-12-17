# Altare Pre-Deployment Hardening Audit

Scope: `infrastructure/altare/` (Dockerfile, entrypoint), `backend/app/core/config.py` altare-cloud profile, `backend/app/core/database.py` (SQLite concurrency), `backend/app/services/supervisor.py` (commit sites), `.github/workflows/build-ghcr.yml`. Working tree clean at `1cc29b1`. **No source modified yet** — this is findings + the fixes to apply.

## Findings (severity)

### CRITICAL
| # | Finding | Risk |
|---|---|---|
| C1 | **Entrypoint starts all 3 roles concurrently; each runs `init_db()` → Alembic `upgrade head` on the same SQLite file.** Concurrent Alembic upgrades on one DB risk a corrupted/misaligned `alembic_version` table or locked-table errors at startup. | Container may fail to boot or leave DB mid-migration. |
| C2 | **HEALTHCHECK hardcodes port 8000** but the container binds `${PORT}` (Altare assigns the service port). If Altare assigns ≠8000, the health check permanently fails → container marked unhealthy/restarted. | Service never marked healthy on Altare. |
| C3 | **No SIGKILL escalation / graceful wait on shutdown.** `on_shutdown` sends SIGTERM to the process group then `wait` (no timeout) then exit 0. A child that ignores SIGTERM (or the ffmpeg grandchild in a separate session via `runuser`) can hang container stop indefinitely or be left orphaned. | Slow or failed container stops; orphaned ffmpeg publisher. |
| C4 | **`/data` writability not verified as the effective user.** chown only happens when entrypoint runs as root; if Altare runs the container already as uid 10002, chown is skipped and a volume not owned by 10002 causes silent write failures (DB, media, backups all on /data). | Silent corruption / startup crash on first write. |

### HIGH
| # | Finding | Risk |
|---|---|---|
| H1 | **~20 bare `db.commit()` sites in supervisor.py** (leases, metrics, state transitions) plus API route commits. SQLite WAL + busy_timeout(5s) exists, but concurrent writer processes (API + worker + scheduler) on the same `/data/streamvault.db` can still hit "database is locked". `write_with_retry()` exists in `database.py` but is unused by supervisor/routes. | Intermittent write failures under load; stream state desync. |
| H2 | **No ordering guarantee that migrations finish before worker starts publishing.** Worker reconciles and spawns ffmpeg immediately; if migrations haven't completed, schema may be missing columns (`lease_epoch`, `yt_status`...) → worker errors. | Worker crash-loop at boot until migrations finish. |

### MEDIUM
| # | Finding | Risk |
|---|---|---|
| M1 | **RTMPS stream key is in ffmpeg's argv** → visible in `/proc/<pid>/cmdline` and `ps` output to anyone who can read the container's process table (root/platform; appuser sees own processes). | Key exposure to platform admin / same-container processes. Unavoidable with ffmpeg CLI; documented accepted risk. |
| M2 | **Entrypoint `wait -n`**: if the scheduler exits first (e.g., transient DB error at boot), the whole container shuts down before API/worker are healthy. | Flaky restarts during boot ordering races. |
| M3 | Logs go to `/tmp/sv-*.log` inside the container; not rotated. | Disk fill on /data? No — /tmp is container layer (ephemeral). Minor. |

### LOW
| # | Finding |
|---|---|
| L1 | `docker build-push-action` `cache-from/type=gha` requires GitHub Actions cache — fine on GHCR. |
| L2 | No `.dockerignore` — build context includes repo (not secrets). Minor. |

## Checks already satisfied
- GHCR workflow: `permissions: packages: write, contents: read`, `github.token`, dynamic owner `${{ github.repository_owner }}`, no hardcoded names/credentials. ✓
- Image platform: `linux/amd64` in workflow. ✓
- No secrets in Dockerfile layers or ENV (secrets are runtime-injected only). ✓
- Stream key never returned by API / in events / scrubbed from ffmpeg stderr logs. ✓
- local-pc and Windows Service runtimes untouched. ✓
- Real ffmpeg+ffprobe bundled with build-time codec/protocol assertions. ✓

## Fixes to apply (now)
1. `infrastructure/altare/entrypoint.sh`: run `alembic upgrade head` once before children; export `STREAMVAULT_SKIP_MIGRATIONS=1` so children skip alembic (integrity check only); verify `/data` writable as effective user before starting; graceful shutdown with SIGTERM → grace wait → SIGKILL escalation; track child PIDs; health-check-port consistency.
2. `infrastructure/altare/Dockerfile`: HEALTHCHECK uses `${PORT:-8000}`.
3. `backend/app/core/database.py`: support `STREAMVAULT_SKIP_MIGRATIONS`; add `commit_with_retry()` helper.
4. `backend/app/services/supervisor.py`: replace bare `db.commit()` hot sites with `commit_with_retry()`.

Then re-run tests and produce the final checklist.
