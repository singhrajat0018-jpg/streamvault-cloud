"""Backup & restore (Phase 9K).

SQLite: uses the online backup API (safe while running) → single-file snapshot.
PostgreSQL: pg_dump / pg_restore via subprocess argv (password via env, never argv).
Retention: keep newest N. Restore verification re-opens the snapshot and counts streams."""
import os, shutil, sqlite3, subprocess, glob, time
from datetime import datetime, timezone
from ..core.config import settings

def _ts(): return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

def _pg_parts(url: str):
    # postgresql+psycopg2://user:pass@host:port/db
    rest = url.split("://", 1)[-1]
    creds, _, hostdb = rest.partition("@")
    user, _, pw = creds.partition(":")
    hostport, _, db = hostdb.partition("/")
    host, _, port = hostport.partition(":")
    return {"user": user, "password": pw, "host": host or "localhost", "port": port or "5432", "db": db}

def create_backup(db_url: str = None, out_dir: str = None, retention: int = None) -> dict:
    url = db_url or settings.database_url
    out_dir = out_dir or settings.backup_dir
    os.makedirs(out_dir, exist_ok=True)
    stamp = _ts()
    env = dict(os.environ)
    if url.startswith("sqlite"):
        src = url.split("sqlite:///", 1)[-1].split("sqlite://", 1)[-1]
        src = os.path.abspath(src)
        dest = os.path.join(out_dir, f"streamvault-{stamp}.db")
        sconn = sqlite3.connect(src); dconn = sqlite3.connect(dest)
        try: sconn.backup(dconn)
        finally: sconn.close(); dconn.close()
        kind = "sqlite"
    elif url.startswith("postgres"):
        p = _pg_parts(url); env["PGPASSWORD"] = p["password"]
        dest = os.path.join(out_dir, f"streamvault-{stamp}.sql")
        r = subprocess.run(["pg_dump", "-h", p["host"], "-p", p["port"], "-U", p["user"], "-d", p["db"], "-f", dest],
                           capture_output=True, text=True, env=env, timeout=600)
        if r.returncode != 0: raise RuntimeError(f"pg_dump failed: {r.stderr[:500]}")
        kind = "postgres"
    else:
        raise ValueError("unsupported database URL for backup")
    keep = retention or settings.backup_retention
    files = sorted(glob.glob(os.path.join(out_dir, "streamvault-*")))
    for old in files[:-keep] if keep > 0 else []:
        try: os.remove(old)
        except Exception: pass
    return {"path": dest, "kind": kind, "size_bytes": os.path.getsize(dest), "created_at": stamp, "retention_kept": keep}

def verify_sqlite_snapshot(path: str) -> dict:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        streams = conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0] if "streams" in tables else 0
        running = conn.execute("SELECT COUNT(*) FROM streams WHERE desired_state='RUNNING'").fetchone()[0] if "streams" in tables else 0
        return {"tables": len(tables), "streams": streams, "desired_running": running, "ok": "streams" in tables}
    finally: conn.close()

def list_backups(out_dir: str = None) -> list:
    out_dir = out_dir or settings.backup_dir
    out = []
    for f in sorted(glob.glob(os.path.join(out_dir, "streamvault-*")), reverse=True):
        out.append({"path": f, "name": os.path.basename(f), "size_bytes": os.path.getsize(f),
                    "modified_at": datetime.fromtimestamp(os.path.getmtime(f), timezone.utc).isoformat()})
    return out
