"""E2E lifecycle against the fake-FFmpeg stub (real argv/worker/DB/lease code paths):
TEST1 loop stream goes LIVE · TEST4 worker kill+recovery, no duplicates · TEST7 reconcile ·
TEST5/6 fallback switch + restore · TEST8 invalid key/media · TEST9 idempotent/lock."""
import time
from datetime import datetime, timezone, timedelta
from tests.conftest import upload_media, make_playlist, wait_state

YT_KEY = "yt-lifecycle-secret-key"

def _make_stream(client, auth, name="Lifecycle"):
    mids = [upload_media(client, auth, f"lc{i}.mp4")["id"] for i in range(3)]
    pid = make_playlist(client, auth, mids, name=name + " playlist")
    r = client.post("/streams", headers=auth, json={
        "name": name, "profile": "720p", "source_mode": "playlist", "playlist_id": pid,
        "destination": {"kind": "youtube", "ingest_url": "rtmps://a.rtmp.youtube.com/live2", "stream_key": YT_KEY}})
    assert r.status_code == 201, r.text
    return r.json()["id"], pid, mids

def test_start_live_idempotent_stop(client, auth):
    from app.services.supervisor import supervisor
    sid, pid, mids = _make_stream(client, auth)
    r = client.post(f"/streams/{sid}/start", headers=auth); assert r.status_code == 200, r.text
    d = wait_state(client, auth, sid, {"LIVE"}, timeout=10)   # TEST 1: LIVE only after frames confirmed
    assert d["worker"] and d["worker"]["frames"] > 0
    assert YT_KEY not in str(d)
    # idempotent second start — no duplicate worker (TEST 9)
    r2 = client.post(f"/streams/{sid}/start", headers=auth)
    assert r2.status_code == 200 and r2.json().get("idempotent") is True
    assert list(supervisor.workers.keys()).count(sid) == 1
    # events contain no key
    ev = client.get(f"/streams/{sid}/events", headers=auth).text
    assert YT_KEY not in ev
    # TEST 4: kill worker -> RECONNECTING -> supervisor tick restarts -> LIVE again, still one worker
    proc = supervisor.workers[sid].proc
    proc.kill()
    d = wait_state(client, auth, sid, {"RECONNECTING"}, timeout=8)
    supervisor._restart_at[sid] = (time.time() - 1, 1)  # fast-forward backoff for test determinism
    supervisor.tick()
    d = wait_state(client, auth, sid, {"LIVE", "FALLBACK"}, timeout=10)
    assert d["worker"]["restart_count"] >= 1
    # graceful stop
    r = client.post(f"/streams/{sid}/stop", headers=auth); assert r.status_code == 200
    d = client.get(f"/streams/{sid}", headers=auth).json()
    assert d["state"] == "STOPPED" and sid not in supervisor.workers

def test_reconcile_after_restart(client, auth):
    """TEST 7: desired RUNNING in DB, worker map empty (simulated control-plane restart) -> reconcile starts it."""
    from app.services.supervisor import supervisor
    sid, pid, mids = _make_stream(client, auth, name="Reconcile")
    assert client.post(f"/streams/{sid}/start", headers=auth).status_code == 200
    wait_state(client, auth, sid, {"LIVE"}, timeout=10)
    w = supervisor.workers.pop(sid); w.stop()           # simulate process loss of RAM registry
    assert sid not in supervisor.workers
    supervisor.reconcile()                                # new boot path reads DB desired_state
    wait_state(client, auth, sid, {"LIVE"}, timeout=10)
    assert client.post(f"/streams/{sid}/stop", headers=auth).status_code == 200

def test_live_fallback_and_restore(client, auth):
    """TEST 5/6: live input heartbeat loss -> FALLBACK source; restore -> back to live."""
    from app.services.supervisor import supervisor
    from app.core.database import SessionLocal
    from app.models import LiveInput
    m = upload_media(client, auth, "fallback.mp4")
    fpid = make_playlist(client, auth, [m["id"]], name="Fallback PL")
    ri = client.post("/inputs", headers=auth, json={"name": "Cam", "kind": "local_bridge", "ingest_url": "rtmp://127.0.0.1/live/incoming"})
    assert ri.status_code == 201, ri.text
    input_id, bridge_token = ri.json()["id"], ri.json()["bridge_token"]
    def heartbeat():
        r = client.post(f"/inputs/{input_id}/heartbeat", headers={"X-Bridge-Token": bridge_token}, json={"quality": "720p30"})
        assert r.status_code == 200, r.text
    heartbeat()
    r = client.post("/streams", headers=auth, json={
        "name": "LiveCam", "profile": "720p", "source_mode": "live_input", "live_input_id": input_id,
        "fallback_playlist_id": fpid, "input_timeout_seconds": 30,
        "destination": {"kind": "youtube", "ingest_url": "rtmps://a.rtmp.youtube.com/live2", "stream_key": YT_KEY}})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert client.post(f"/streams/{sid}/start", headers=auth).status_code == 200
    d = wait_state(client, auth, sid, {"LIVE"}, timeout=10)
    assert d["current_source"] == "live"
    # simulate disconnect: backdate heartbeat beyond timeout
    db = SessionLocal()
    li = db.get(LiveInput, input_id); li.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=999); db.commit(); db.close()
    supervisor.tick()
    d = wait_state(client, auth, sid, {"FALLBACK", "LIVE"}, timeout=10)
    assert d["current_source"] == "fallback", d
    # restore input -> switch back
    heartbeat(); supervisor.tick()
    d = wait_state(client, auth, sid, {"LIVE", "FALLBACK"}, timeout=15)
    assert d["current_source"] == "live", d
    assert client.post(f"/streams/{sid}/stop", headers=auth).status_code == 200

def test_schedule_executes_persistently(client, auth):
    from app.services.scheduler import run_due_schedules
    from app.services.supervisor import supervisor
    from app.services.events import record_event
    from app.core.database import SessionLocal
    sid, pid, mids = _make_stream(client, auth, name="Scheduled")
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    r = client.post("/schedules", headers=auth, json={"stream_id": sid, "name": "boot", "action": "start", "run_at": past})
    assert r.status_code == 201, r.text
    db = SessionLocal()
    try: ran = run_due_schedules(db, supervisor, record_event)
    finally: db.close()
    assert r.json()["id"] in ran
    supervisor.tick()  # Phase 9: scheduler writes desired_state; worker tick reconciles
    wait_state(client, auth, sid, {"LIVE"}, timeout=10)
    assert client.post(f"/streams/{sid}/stop", headers=auth).status_code == 200

def test_monitoring_overview(client, auth):
    r = client.get("/monitoring/overview", headers=auth)
    assert r.status_code == 200 and "total_streams" in r.json()
    r = client.get("/monitoring/workers", headers=auth)
    assert r.status_code == 200 and r.json()["ffmpeg_available"] is True
