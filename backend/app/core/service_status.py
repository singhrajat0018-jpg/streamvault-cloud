"""In-process service status holder (Phase 3). Updated by the service core;
read by GET /service/status. Also mirrored to <data>/runtime/service-status.json
by the core for out-of-process diagnostics."""
import os, threading
from datetime import datetime, timezone

_lock = threading.Lock()
_status = {"state": "CREATED", "mode": "unknown", "pid": os.getpid(), "started_at": None,
           "api": None, "updated_at": None}

def set_status(state: str, **kw) -> dict:
    with _lock:
        _status["state"] = state
        _status["updated_at"] = datetime.now(timezone.utc).isoformat()
        if state == "RUNNING" and not _status.get("started_at"):
            _status["started_at"] = _status["updated_at"]
        _status.update(kw)
        return dict(_status)

def get_status() -> dict:
    with _lock: return dict(_status)
