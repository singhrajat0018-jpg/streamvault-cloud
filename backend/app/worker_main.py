"""Standalone cloud worker process (production). Reconciles desired state from Postgres, owns leases."""
from .core.database import init_db
from .services.supervisor import Supervisor

if __name__ == "__main__":
    init_db()
    sup = Supervisor()
    print(f"[streamvault-worker] starting host={sup.host} fake={__import__('app.core.config', fromlist=['settings']).settings.fake_ffmpeg}", flush=True)
    sup.run_forever()
