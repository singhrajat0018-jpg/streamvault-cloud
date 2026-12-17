# PHASE 9K — Backup & Disaster Recovery

## What is backed up
PostgreSQL (authoritative: streams, desired_state, leases, schedules, credentials-encrypted, events) via `POST /admin/backups` (admin only) → `pg_dump` custom file in `STREAMVAULT_BACKUP_DIR`, retention newest N (`STREAMVAULT_BACKUP_RETENTION`, default 7). Media lives in object storage — enable **bucket versioning + lifecycle rules** at the storage layer (deployment obligation; local-disk backend is dev-only). **Backups must be encrypted at rest by your storage/volume layer** — snapshot files contain encrypted stream keys (Fernet), but metadata still matters.

## Verified (Phase 9 execution)
SQLite snapshot round-trip test: backup created from the test DB, restored file re-opened read-only, tables/streams counted, retention pruning asserted (`test_phase9.py::test_backup_sqlite_roundtrip`). PostgreSQL dump/restore was **not executed** (no Docker/Postgres in the execution environment) — procedure below, verify on first prod deploy.

## Restore procedure (Postgres)
1. Stop api/scheduler/worker (`docker compose stop api scheduler worker-a`).
2. `pg_restore -h db -U streamvault -d streamvault --clean <backup.sql>` (or `psql < file` for plain dumps).
3. Verify: `SELECT count(*) FROM streams; SELECT count(*) FROM streams WHERE desired_state='RUNNING';` — stream configs and desired states must survive.
4. `docker compose up -d` — workers reconcile `desired_state=RUNNING` streams on boot (leases re-acquired, stale PIDs on the host reaped). Expect a broadcast interruption during restore; it is reported via stream events, not hidden.

## Total-loss rebuild
New host → Docker → restore DB → restore object-storage bucket (versioning) → set env (encryption key **must** match the backup or stored stream keys are unrecoverable — store it in your secret manager, never only on the lost host) → workers reconcile automatically.

## Schedule
Run backups from cron/systemd on the host (e.g. daily 03:00 UTC) calling the admin endpoint with a service token, and copy off-host. Test a restore quarterly.
