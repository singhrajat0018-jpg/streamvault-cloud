from ..models import StreamEvent
from ..core.broker import broker
from ..core.security import scrub

def record_event(db, *, stream_id="", user_id="", level="info", kind="event", message="", secrets=()):
    msg = scrub(message, *secrets)
    ev = StreamEvent(stream_id=stream_id, user_id=user_id, level=level, kind=kind, message=msg[:2000])
    db.add(ev); db.commit(); db.refresh(ev)
    payload = {"type": "stream_event", "stream_id": stream_id, "level": level, "kind": kind, "message": msg[:2000], "event_id": ev.id, "created_at": str(ev.created_at)}
    broker.publish("system", payload)
    if stream_id: broker.publish(f"stream:{stream_id}", payload)
    return ev

def audit(db, user_id, action, target="", detail=""):
    from ..models import AuditLog
    db.add(AuditLog(user_id=user_id, action=action, target=target, detail=scrub(detail)[:1000])); db.commit()
