"""Standalone scheduler process (production). Executes due persisted schedules every 15s."""
import time
from .core.database import init_db, SessionLocal
from .services.scheduler import run_due_schedules
from .services.events import record_event
from .services.supervisor import Supervisor

if __name__ == "__main__":
    init_db()
    sup = Supervisor()
    while True:
        db = SessionLocal()
        try: run_due_schedules(db, sup, record_event)
        except Exception: db.rollback()
        finally: db.close()
        time.sleep(15)
