"""Alert evaluation + optional webhook notification (Phase 9M). Pure evaluation over DB state,
so it is unit-testable without any external service."""
import json, urllib.request
from datetime import datetime, timezone, timedelta
from ..core.config import settings
from ..models import Stream, StreamingWorker, MediaFile

def _now(): return datetime.now(timezone.utc)
def _aware(dt): return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

def evaluate_alerts(db) -> list:
    alerts = []
    now = _now()
    # stream offline while desired RUNNING
    for s in db.query(Stream).filter(Stream.desired_state == "RUNNING").all():
        if s.state == "FAILED":
            alerts.append({"level": "error", "kind": "stream_failed", "stream_id": s.id,
                           "message": f"stream '{s.name}' FAILED: {s.last_error[:200]}"})
        elif s.state in ("STOPPED",):
            alerts.append({"level": "warning", "kind": "stream_offline", "stream_id": s.id,
                           "message": f"stream '{s.name}' desired RUNNING but state={s.state}"})
        lf = _aware(s.last_frame_at)
        if s.state == "LIVE" and lf and (now - lf).total_seconds() > settings.stall_seconds:
            alerts.append({"level": "error", "kind": "ffmpeg_stalled", "stream_id": s.id,
                           "message": f"stream '{s.name}' has no new frames for {int((now-lf).total_seconds())}s (stall threshold {settings.stall_seconds}s)"})
    # worker heartbeat stale while lease claimed
    stale_cutoff = now - timedelta(seconds=settings.lease_seconds * 3)
    for w in db.query(StreamingWorker).filter(StreamingWorker.status.in_(["LIVE", "STARTING"])).all():
        hb = _aware(w.last_heartbeat_at)
        if hb and hb < stale_cutoff:
            alerts.append({"level": "warning", "kind": "worker_stale", "stream_id": w.stream_id,
                           "message": f"worker {w.worker_host} heartbeat stale since {hb.isoformat()}"})
    # storage pressure (>85% of plan across all media)
    used = sum(m.size_bytes or 0 for m in db.query(MediaFile).all())
    limit = settings.max_storage_gb * 1024 ** 3
    if limit and used / limit > 0.85:
        alerts.append({"level": "warning", "kind": "disk_pressure", "stream_id": "",
                       "message": f"object storage at {used/limit:.0%} of plan ({used} bytes)"})
    # DB/Redis health
    try:
        from sqlalchemy import text
        db.execute(text("SELECT 1"))
    except Exception as e:
        alerts.append({"level": "error", "kind": "database_unavailable", "stream_id": "", "message": str(e)[:200]})
    from ..core.broker import broker
    if settings.redis_url and not broker.using_redis:
        alerts.append({"level": "warning", "kind": "redis_unavailable", "stream_id": "",
                       "message": "Redis configured but unreachable; falling back to in-process coordination (single-host only safe)"})
    return alerts

def notify_webhook(alerts: list, url: str = "") -> dict:
    target = url or settings.alert_webhook_url
    if not target: return {"sent": False, "reason": "no webhook configured (STREAMVAULT_ALERT_WEBHOOK_URL)"}
    if not alerts: return {"sent": False, "reason": "no alerts"}
    body = json.dumps({"source": "streamvault", "alerts": alerts}).encode()
    req = urllib.request.Request(target, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return {"sent": True, "status": r.status}
    except Exception as e:
        return {"sent": False, "reason": str(e)[:300]}
