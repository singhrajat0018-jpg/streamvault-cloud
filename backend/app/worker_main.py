"""Standalone cloud worker process (production). Reconciles desired state from Postgres, owns leases."""
from .core.database import init_db
from .core.config import validate_for_production
from .services.supervisor import Supervisor
import signal

if __name__ == "__main__":
    validate_for_production()
    from .core.local_runtime import init_local_runtime
    from .core.paths import LocalPaths
    _info = init_local_runtime()
    init_db(backups_dir=LocalPaths().backups_dir if _info.get("local") else "",
            skip_migrations=os.environ.get("STREAMVAULT_SKIP_MIGRATIONS") == "1")
    _sup = Supervisor()
    def _stop(sig, frame):
        _sup._stop.set()
        for w in list(_sup.workers.values()):
            try: w.stop()
            except Exception: pass
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print(f"[streamvault-worker] starting host={_sup.host} fake={__import__('app.core.config', fromlist=['settings']).settings.fake_ffmpeg}", flush=True)
    # Register this host as a cloud server immediately; reconcile() inside
    # run_forever heartbeats it every tick and places streams onto it.
    try:
        from .core.database import SessionLocal
        from .services.capacity import ensure_local_server
        _db = SessionLocal(); _srv = ensure_local_server(_db, _sup.host); _sup.server_id = _srv.id; _db.close()
        print(f"[streamvault-worker] registered server_id={_srv.id} vcpu={_srv.vcpu} ram_gb={_srv.ram_gb}", flush=True)
    except Exception as e:
        print(f"[streamvault-worker] server registration deferred (will retry on tick): {e}", flush=True)
    _sup.run_forever()
