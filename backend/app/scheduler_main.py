"""Standalone scheduler (production): writes desired_state only; workers reconcile (Phase 9, audit H8)."""
import time
from .core.database import init_db, SessionLocal
from .core.config import validate_for_production
from .services.scheduler import run_due_schedules
from .services.events import record_event

if __name__ == "__main__":
    validate_for_production()
    from .core.local_runtime import init_local_runtime
    from .core.paths import LocalPaths
    _info = init_local_runtime()
    init_db(backups_dir=LocalPaths().backups_dir if _info.get("local") else "",
            skip_migrations=os.environ.get("STREAMVAULT_SKIP_MIGRATIONS") == "1")
    while True:
        db = SessionLocal()
        try: run_due_schedules(db, None, record_event)
        except Exception: db.rollback()
        finally: db.close()
        time.sleep(15)
