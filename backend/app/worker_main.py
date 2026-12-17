"""Standalone cloud worker process (production). Reconciles desired state from Postgres, owns leases."""
from .core.database import init_db
from .core.config import validate_for_production
from .services.supervisor import Supervisor
import signal

if __name__ == "__main__":
    validate_for_production()
    init_db()
    _sup = Supervisor()
    def _stop(sig, frame):
        _sup._stop.set()
        for w in list(_sup.workers.values()):
            try: w.stop()
            except Exception: pass
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print(f"[streamvault-worker] starting host={_sup.host} fake={__import__('app.core.config', fromlist=['settings']).settings.fake_ffmpeg}", flush=True)
    _sup.run_forever()
