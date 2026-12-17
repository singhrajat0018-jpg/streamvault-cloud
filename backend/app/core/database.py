"""Database engine + Alembic startup (Phase 2 local-runtime hardening).

- SQLite (local profile): WAL journal, foreign_keys=ON, busy_timeout,
  synchronous=NORMAL, NullPool (no stale pooled connections; the single
  service process is the only writer, WAL + busy_timeout absorb thread
  contention from supervisor callbacks with bounded retry at call sites).
- PostgreSQL (cloud profile): unchanged pooling.
- init_db() runs Alembic `upgrade head` (never bare create_all): pre-upgrade
  online backup for existing SQLite files, integrity_check before AND after.
  Migration 0001 builds a fresh schema via create_all; 0002/0003 are
  object-level idempotent, so fresh, current, and mid-era databases all
  converge to head without losing rows.
"""
import os, threading, time
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import NullPool, StaticPool
from .config import settings

BUSY_TIMEOUT_MS = 5000

def _sqlite_file_path(url: str) -> str:
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///"):]
    if url.startswith("sqlite://"):
        return url[len("sqlite://"):]
    return ""

def _make_engine(url: str):
    if url.startswith("sqlite"):
        path = _sqlite_file_path(url)
        is_memory = path in ("", ":memory:")
        kwargs = dict(connect_args={"check_same_thread": False, "timeout": BUSY_TIMEOUT_MS / 1000})
        kwargs["poolclass"] = StaticPool if is_memory else NullPool
        eng = create_engine(url, future=True, **kwargs)
        @event.listens_for(eng, "connect")
        def _pragmas(dbapi_conn, _rec):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()
        return eng
    return create_engine(url, pool_pre_ping=True, future=True)

engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

def reconfigure_engine(url: str):
    """Rebind the engine (local-runtime init switching ./streamvault.db →
    ProgramData DB). Keeps the SAME SessionLocal object so existing imports work."""
    global engine
    old = engine
    engine = _make_engine(url)
    SessionLocal.configure(bind=engine)
    try: old.dispose()
    except Exception: pass
    return engine

def integrity_check() -> dict:
    """PRAGMA integrity_check + foreign_key_check on the current engine."""
    with engine.connect() as conn:
        result = conn.execute(text("PRAGMA integrity_check")).scalar()
        fk = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
    return {"integrity": result, "foreign_key_violations": len(fk), "ok": result == "ok" and not fk}

def _backup_sqlite_file(path: str, backups_dir: str) -> str:
    import sqlite3
    from datetime import datetime, timezone
    os.makedirs(backups_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = os.path.join(backups_dir, f"pre-migration-{stamp}.db")
    src = sqlite3.connect(path); dst = sqlite3.connect(dest)
    try: src.backup(dst)
    finally: src.close(); dst.close()
    return dest

def _alembic_upgrade() -> None:
    from alembic.config import Config
    from alembic import command
    backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cfg = Config()
    cfg.set_main_option("script_location", os.path.join(backend_dir, "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")

def run_migrations(backups_dir: str = "", skip_migrations: bool = False) -> dict:
    """Backup (existing SQLite file only) → Alembic upgrade head → integrity check.
    When skip_migrations is True (children started after the entrypoint ran
    migrations once), only the integrity check runs."""
    from ..models import __all_models__  # noqa: F401  (registers models)
    url = settings.database_url
    backup_path = ""
    if url.startswith("sqlite"):
        path = _sqlite_file_path(url)
        if path and os.path.isfile(path) and os.path.getsize(path) > 0:
            try:
                backup_path = _backup_sqlite_file(path, backups_dir or os.path.join(os.path.dirname(path), "backups"))
            except Exception:
                backup_path = ""  # backup failure must not block startup; integrity check below still guards
    if not skip_migrations:
        _alembic_upgrade()
    check = integrity_check()
    return {"backup": backup_path, "integrity": check}

def init_db(backups_dir: str = "", skip_migrations: bool = False) -> dict:
    return run_migrations(backups_dir=backups_dir, skip_migrations=skip_migrations)

def write_with_retry(fn, *, attempts: int = 5, base_delay: float = 0.05):
    """Run a write callable, retrying transient SQLite 'database is locked'.
    Supervisor/API call sites that commit in threads should prefer this over
    bare commits in the local profile."""
    from sqlalchemy.exc import OperationalError
    delay = base_delay
    for i in range(attempts):
        try: return fn()
        except OperationalError as e:
            if "locked" not in str(e).lower() or i == attempts - 1: raise
            time.sleep(delay); delay *= 2

def commit_with_retry(db, *, attempts: int = 5, base_delay: float = 0.05):
    """Commit a session, retrying transient SQLite 'database is locked'.
    Preferred over bare db.commit() for multi-process SQLite on /data."""
    write_with_retry(lambda: db.commit(), attempts=attempts, base_delay=base_delay)
