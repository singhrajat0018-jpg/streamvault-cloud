"""Persistent scheduler: next_run computation (once/daily/weekly, tz-aware) + due execution."""
from datetime import datetime, timezone, timedelta

def _aware(dt): return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

def _tz(tzname):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tzname or "UTC")
    except Exception:
        return timezone.utc

def compute_next(schedule, from_dt=None):
    """schedule: object with recurrence, run_at, time_of_day, weekday, timezone."""
    now = from_dt or datetime.now(timezone.utc)
    tz = _tz(getattr(schedule, "timezone", "UTC"))
    local_now = now.astimezone(tz)
    rec = getattr(schedule, "recurrence", "once")
    if rec == "once":
        ra = _aware(getattr(schedule, "run_at", None))
        return ra
    hh, mm = 9, 0
    tod = getattr(schedule, "time_of_day", "09:00") or "09:00"
    try: hh, mm = [int(x) for x in tod.split(":")[:2]]
    except Exception: pass
    if rec == "daily":
        cand = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= local_now: cand += timedelta(days=1)
        return cand.astimezone(timezone.utc)
    if rec == "weekly":
        wd = getattr(schedule, "weekday", 0) or 0
        cand = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        delta = (wd - local_now.weekday()) % 7
        cand += timedelta(days=delta)
        if cand <= local_now: cand += timedelta(days=7)
        return cand.astimezone(timezone.utc)
    return None

def run_due_schedules(db, supervisor=None, record_event=None):
    """Phase 9: the scheduler ONLY writes desired_state. Workers reconcile it on their tick
    (audit H8: the scheduler container has no FFmpeg and must not own publishers)."""
    from ..models import StreamSchedule, Stream
    now = datetime.now(timezone.utc)
    due = (db.query(StreamSchedule).filter(StreamSchedule.enabled == True).all())
    executed = []
    for sch in due:
        nxt = _aware(sch.next_run_at) or compute_next(sch)
        if nxt and nxt <= now:
            s = db.get(Stream, sch.stream_id)
            if s:
                try:
                    if sch.action == "start":
                        s.desired_state = "RUNNING"
                    elif sch.action == "stop":
                        s.desired_state = "STOPPED"
                    elif sch.action == "activate_playlist" and sch.playlist_id:
                        s.playlist_id = sch.playlist_id; s.desired_state = "RUNNING"
                    db.commit()
                    if record_event:
                        record_event(db, stream_id=s.id, level="info", kind="schedule_executed", message=f"schedule '{sch.name}' → {sch.action} (desired_state={s.desired_state}; workers will reconcile)")
                    executed.append(sch.id)
                except Exception as e:
                    if record_event:
                        record_event(db, stream_id=s.id, level="error", kind="schedule_failed", message=str(e)[:500])
            sch.last_run_at = now
            sch.next_run_at = None if sch.recurrence == "once" else compute_next(sch, now)
            if sch.recurrence == "once": sch.enabled = False
            db.commit()
    return executed
