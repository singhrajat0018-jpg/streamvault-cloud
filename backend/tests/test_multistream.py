"""Phase 9 multi-stream autoscaling acceptance tests (fake-FFmpeg lifecycle paths,
real supervisor/placement/DB code). Real-FFmpeg capacity numbers live in
docs/PHASE9_MULTISTREAM.md from services/benchmark.py runs — not assumed here."""
import time, uuid
from datetime import datetime, timezone, timedelta
import pytest
from tests.conftest import upload_media, make_playlist, wait_state

YT = "yt-multistream-secret"

@pytest.fixture(autouse=True)
def _hygiene():
    yield
    # restore platform invariants after every test in this module
    from app.core.database import SessionLocal
    from app.services import capacity as cap
    from app.services.supervisor import supervisor
    db = SessionLocal()
    try:
        cap.set_effective_limit(db, 5)
        for sid in list(supervisor.workers.keys()):
            s = db.get(cap.Stream, sid)
            if s:
                s.desired_state = "STOPPED"; db.commit()
                try: supervisor.stop_stream(db, s)
                except Exception: pass
        # decommission module test servers (leave the implicit local worker server alive)
        for srv in db.query(cap.CloudServer).filter(cap.CloudServer.host_id.like("test-%")).all():
            srv.status = "DECOMMISSIONED"; srv.draining = True; db.commit()
        for srv in db.query(cap.CloudServer).filter(cap.CloudServer.host_id.like("hetzner:999%")).all():
            srv.status = "DECOMMISSIONED"; srv.draining = True; db.commit()
    finally: db.close()

@pytest.fixture(scope="module")
def admin_auth(client):
    email = f"admin-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": "password123", "display_name": "Admin"})
    assert r.status_code == 201, r.text
    from app.core.database import SessionLocal
    from app.models import User
    db = SessionLocal(); u = db.query(User).filter(User.email == email).first(); u.role = "admin"; db.commit(); db.close()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}

def _make_stream(client, auth, name, profile="720p"):
    m = upload_media(client, auth, f"{name}.mp4")
    pid = make_playlist(client, auth, [m["id"]], name=f"{name} playlist")
    r = client.post("/streams", headers=auth, json={
        "name": name, "profile": profile, "source_mode": "playlist", "playlist_id": pid,
        "destination": {"kind": "youtube", "ingest_url": "rtmps://a.rtmp.youtube.com/live2", "stream_key": YT}})
    assert r.status_code == 201, r.text
    return r.json()["id"]

def _start(client, auth, sid):
    r = client.post(f"/streams/{sid}/start", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()

def _stop_all(client, auth, sids):
    for sid in sids:
        try: client.post(f"/streams/{sid}/stop", headers=auth)
        except Exception: pass

# ---------- acceptance 1/2/4: five simultaneous, independent workers ----------
def test_five_simultaneous_independent_workers(client, auth):
    from app.services.supervisor import supervisor
    sids = [_make_stream(client, auth, f"MS-{i}") for i in range(5)]
    try:
        for sid in sids: _start(client, auth, sid)
        for sid in sids:
            d = wait_state(client, auth, sid, {"LIVE"}, timeout=15)
            assert d["worker"]["frames"] > 0 and d["assigned_server_id"]
        pids = {supervisor.workers[s].pid for s in sids}
        assert len(pids) == 5 and all(supervisor.workers[s].alive for s in sids)
        d = [client.get(f"/streams/{s}", headers=auth).json() for s in sids]
        assert len({x["playlist_id"] for x in d}) == 5  # independent playlists
        assert YT not in str(d)
        # stop one -> other four continue (acceptance 4)
        victim, survivors = sids[2], [s for s in sids if s != sids[2]]
        survivor_pids = {s: supervisor.workers[s].pid for s in survivors}
        assert client.post(f"/streams/{victim}/stop", headers=auth).status_code == 200
        time.sleep(0.5)
        for s in survivors:
            assert supervisor.workers[s].alive and supervisor.workers[s].pid == survivor_pids[s]
            assert client.get(f"/streams/{s}", headers=auth).json()["state"] == "LIVE"
        assert client.get(f"/streams/{victim}", headers=auth).json()["state"] == "STOPPED"
    finally: _stop_all(client, auth, sids)

# ---------- acceptance 8/9: sixth queued at limit 5; limit raise re-evaluates ----------
def test_sixth_queued_then_promoted_on_limit_raise(client, auth, admin_auth):
    from app.services.supervisor import supervisor
    from app.core.database import SessionLocal
    from app.models import Stream
    sids = [_make_stream(client, auth, f"Q-{i}") for i in range(6)]
    try:
        for sid in sids[:5]: _start(client, auth, sid)
        for sid in sids[:5]: wait_state(client, auth, sid, {"LIVE"}, timeout=15)
        r6 = _start(client, auth, sids[5])
        assert r6.get("queued") is True and r6["state"] == "QUEUED" and "limit" in r6["reason"], r6
        supervisor.tick()
        d6 = client.get(f"/streams/{sids[5]}", headers=auth).json()
        assert d6["state"] == "QUEUED" and d6["assigned_server_id"] is None
        # raising the limit evaluates capacity and promotes on the next tick
        assert client.put("/admin/capacity/limit", headers=admin_auth, json={"limit": 10}).status_code == 200
        supervisor.tick()
        d6 = wait_state(client, auth, sids[5], {"LIVE"}, timeout=15)
        assert d6["assigned_server_id"] and d6["worker"]["frames"] > 0
        db = SessionLocal(); placed = db.query(Stream).filter(Stream.assigned_server_id.isnot(None)).count(); db.close()
        assert placed <= 10
    finally:
        _stop_all(client, auth, sids)
        db = SessionLocal()
        from app.services import capacity as cap; cap.set_effective_limit(db, 5); db.close()

# ---------- resource-aware placement (§3): oversized stream rejected by a small server ----------
def test_resource_aware_placement_cpu_and_ram(client, auth):
    from app.core.database import SessionLocal
    from app.services import capacity as cap
    from app.models import CloudServer
    db = SessionLocal()
    originals = {}
    try:
        for s in db.query(CloudServer).all():
            originals[s.id] = s.status
            if not s.host_id.startswith("test-"): s.status = "DECOMMISSIONED"
        db.commit()
        tiny = cap.register_server(db, "test-tiny-1", vcpu=1, ram_gb=1, max_worker_slots=10)
        sid = _make_stream(client, auth, "Big1080", profile="1080p")
        stream = db.get(cap.Stream, sid)
        est = cap.estimate_for_stream(stream)
        assert est["cpu_cores"] > tiny.vcpu * 0.8  # 1080p profile (1.4 cores) cannot fit 1 vCPU at 80% headroom
        ok, why = cap._server_fits(db, tiny, est)
        assert not ok and "CPU" in why, why
        srv, why = cap.choose_server(db, stream, est)
        assert srv is None and "CPU" in why
        # one 720p fits the tiny envelope (0.65 <= 0.8 usable cores); a second must not
        small = _make_stream(client, auth, "Small720", profile="720p")
        est720 = cap.estimate_for_stream(db.get(cap.Stream, small))
        ok720, why720 = cap._server_fits(db, tiny, est720)
        assert ok720, why720
        srow = db.get(cap.Stream, small); srow.desired_state = "RUNNING"; db.commit()
        cap.place_stream(db, srow, tiny, est720)
        ok2, why2 = cap._server_fits(db, tiny, est720)
        assert not ok2 and "CPU" in why2  # second 720p exceeds 0.8 usable cores — committed accounting works
    finally:
        for s in db.query(CloudServer).all():
            if s.id in originals: s.status = originals[s.id]
        db.commit(); db.close()

# ---------- acceptance 5: kill one worker, individual recovery ----------
def test_kill_one_worker_recovers_others_untouched(client, auth):
    from app.services.supervisor import supervisor
    a = _make_stream(client, auth, "Kill-A"); b = _make_stream(client, auth, "Kill-B")
    try:
        _start(client, auth, a); _start(client, auth, b)
        wait_state(client, auth, a, {"LIVE"}, timeout=15); wait_state(client, auth, b, {"LIVE"}, timeout=15)
        b_pid = supervisor.workers[b].pid
        supervisor.workers[a].proc.kill()
        wait_state(client, auth, a, {"RECONNECTING"}, timeout=8)
        supervisor._restart_at[a] = (time.time() - 1, 1); supervisor.tick()
        d = wait_state(client, auth, a, {"LIVE"}, timeout=15)
        assert d["worker"]["restart_count"] >= 1 and d["worker"]["frames"] > 0
        assert supervisor.workers[b].pid == b_pid and supervisor.workers[b].alive
        assert client.get(f"/streams/{b}", headers=auth).json()["state"] == "LIVE"
    finally: _stop_all(client, auth, [a, b])

# ---------- acceptance 6: orchestrator restart reconciles; queued never exceeds limit ----------
def test_orchestrator_restart_reconciles_within_limit(client, auth):
    from app.services.supervisor import supervisor
    from app.core.database import SessionLocal
    from app.services import capacity as cap
    sids = [_make_stream(client, auth, f"R-{i}") for i in range(3)]
    try:
        db = SessionLocal(); cap.set_effective_limit(db, 2); db.close()
        for sid in sids[:2]: _start(client, auth, sid)
        for sid in sids[:2]: wait_state(client, auth, sid, {"LIVE"}, timeout=15)
        r3 = _start(client, auth, sids[2]); assert r3.get("queued") is True
        # simulated control-plane/worker restart: RAM registry lost
        for sid in sids[:2]:
            w = supervisor.workers.pop(sid); w.stop()
        db = SessionLocal(); cap.set_effective_limit(db, 2); db.close()
        supervisor.reconcile()
        for sid in sids[:2]: wait_state(client, auth, sid, {"LIVE"}, timeout=15)
        assert client.get(f"/streams/{sids[2]}", headers=auth).json()["state"] == "QUEUED"
        db = SessionLocal(); placed = len(cap.active_streams(db)); db.close()
        assert placed == 2
    finally:
        _stop_all(client, auth, sids)
        db = SessionLocal(); cap.set_effective_limit(db, 5); db.close()

# ---------- acceptance 7: machine failure -> streams fail over to a survivor ----------
def test_machine_failure_fails_over_streams(client, auth):
    from app.core.database import SessionLocal
    from app.services import capacity as cap
    from app.services.supervisor import Supervisor, supervisor
    from app.models import CloudServer
    sid = _make_stream(client, auth, "Failover")
    remote_host = "test-remote-b"
    sup_b = Supervisor(host=remote_host)
    try:
        db = SessionLocal()
        remote = cap.register_server(db, remote_host, vcpu=16, ram_gb=32, max_worker_slots=5)
        s = db.get(cap.Stream, sid)
        s.desired_state = "RUNNING"; s.state = "QUEUED"; db.commit()
        cap.place_stream(db, s, remote)
        db.close()
        sup_b.tick()  # remote worker claims its assigned stream
        d = wait_state(client, auth, sid, {"LIVE"}, timeout=15)
        assert sid in sup_b.workers and sid not in supervisor.workers
        assert d["worker"]["worker_host"] == remote_host
        # machine dies: processes gone, heartbeat goes stale
        for w in list(sup_b.workers.values()): w.stop()
        sup_b.workers.clear()
        db = SessionLocal()
        srv = db.query(CloudServer).filter(CloudServer.host_id == remote_host).first()
        srv.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(minutes=10); db.commit(); db.close()
        supervisor.tick()  # survivor detects, re-queues, re-places, starts — LIVE only via frames
        d = wait_state(client, auth, sid, {"LIVE"}, timeout=15)
        assert sid in supervisor.workers and d["worker"]["frames"] > 0
        assert client.get(f"/streams/{sid}", headers=auth).json()["worker"]["worker_host"] != remote_host
        db = SessionLocal()
        srv = db.query(CloudServer).filter(CloudServer.host_id == remote_host).first()
        assert srv.status == "FAILED"; db.close()
    finally:
        sup_b._stop.set()
        for w in list(sup_b.workers.values()):
            try: w.stop()
            except Exception: pass
        _stop_all(client, auth, [sid])

# ---------- duplicate-worker prevention (§7) ----------
def test_duplicate_worker_prevented_by_lease_and_placement(client, auth):
    from app.services.supervisor import Supervisor, supervisor
    from app.services import capacity as cap
    from app.core.database import SessionLocal
    from app.models import StreamingWorker
    sid = _make_stream(client, auth, "DupGuard")
    sup_b = Supervisor(host="test-dup-b")
    try:
        _start(client, auth, sid)
        wait_state(client, auth, sid, {"LIVE"}, timeout=15)
        a_pid = supervisor.workers[sid].pid
        db = SessionLocal(); stream = db.get(cap.Stream, sid)
        with pytest.raises(Exception):
            sup_b.acquire_lease(db, stream)  # fresh lease owned by A: B is fenced out
        db.close()
        assert sid not in sup_b.workers
        assert supervisor.workers[sid].pid == a_pid and supervisor.workers[sid].alive
    finally:
        sup_b._stop.set(); _stop_all(client, auth, [sid])

# ---------- §5/9: scale-out needs approval; nothing paid is created implicitly ----------
def test_scale_request_approval_gate_and_budget(client, auth, admin_auth, monkeypatch):
    from app.core.database import SessionLocal
    from app.services import capacity as cap
    from app.core.config import settings
    db = SessionLocal(); before = db.query(cap.CloudServer).count(); db.close()
    r = client.post("/cloud/scale-requests", headers=admin_auth, json={"reason": "test demand", "instance_type": "cpx41"})
    assert r.status_code == 201 and r.json()["status"] == "PENDING_APPROVAL", r.text
    rid = r.json()["id"]
    # non-admin cannot approve or even list
    assert client.post(f"/cloud/scale-requests/{rid}/approve", headers=auth, json={}).status_code == 403
    assert client.get("/cloud/scale-requests", headers=auth).status_code == 403
    # approval under the local provider records intent only — no machine invented
    r = client.post(f"/cloud/scale-requests/{rid}/approve", headers=admin_auth, json={})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.text
    db = SessionLocal(); after = db.query(cap.CloudServer).count(); db.close()
    assert after == before
    # budget gate: provisioning refuses an out-of-budget quote even with confirm=True
    from app.services.provisioning import provision, ProvisioningError, quote
    from app.services.cost import estimate
    class FakeP:
        def configured(self): return True
        def create_server(self, **kw): raise AssertionError("paid creation must not happen over budget")
    monkeypatch.setattr(settings, "monthly_budget_usd", 0.01)
    q = estimate(instance_type="cpx41", streams=1)
    assert not q["within_budget"]
    with pytest.raises(ProvisioningError):
        provision(FakeP(), name="x", server_type="cpx41", confirm=True,
                  confirm_monthly_usd=q["monthly_total_usd"], sleep=lambda s: None)
    # and with budget restored + approval, a fake provider provisions and registers cleanly
    monkeypatch.setattr(settings, "monthly_budget_usd", 0.0)
    class FakeOK:
        def configured(self): return True
        def create_server(self, *, name, server_type, image, ssh_key_ids=None, labels=None): return {"server": {"id": 999001}}
        def get_server(self, sid): return {"status": "running", "ipv4_address": "203.0.113.99"}
        def delete_server(self, sid): return {}
    q = quote(instance_type="cpx41")
    res = provision(FakeOK(), name="sv-new", server_type="cpx41", confirm=True,
                    confirm_monthly_usd=q["monthly_total_usd"], sleep=lambda s: None)
    assert res["state"] == "READY"
    db = SessionLocal()
    srv = cap.register_server(db, "hetzner:999001", provider="hetzner", provider_server_id="999001",
                              instance_type="cpx41", vcpu=8, ram_gb=16, monthly_cost_usd=q["compute_usd"])
    assert srv.status == "HEALTHY" and srv.monthly_cost_usd == q["compute_usd"]
    db.close()

# ---------- §6 dashboard + limit endpoints ----------
def test_capacity_dashboard_and_limit_endpoints(client, auth, admin_auth):
    r = client.get("/monitoring/capacity", headers=auth); assert r.status_code == 200, r.text
    d = r.json()
    for k in ("limit", "configured_streams", "active_streams", "queued_streams", "failed_streams",
              "available_slots", "cloud_servers", "cpu_utilization_pct", "ram_utilization_pct",
              "total_outbound_kbps", "estimated_monthly_expenditure_usd", "servers"):
        assert k in d, k
    assert d["limit"] == 5 and d["available_slots"] >= 0
    assert client.put("/admin/capacity/limit", headers=auth, json={"limit": 10}).status_code == 403
    assert client.put("/admin/capacity/limit", headers=admin_auth, json={"limit": 25}).json()["limit"] == 25
    assert client.get("/admin/capacity/limit", headers=admin_auth).json()["limit"] == 25
    assert client.put("/admin/capacity/limit", headers=admin_auth, json={"limit": 5}).json()["limit"] == 5
    ov = client.get("/monitoring/overview", headers=auth).json()
    assert ov["concurrent_limit"] == 5 and "queued_streams" in ov and "cloud_server_count" in ov
    m = client.get("/metrics"); assert m.status_code == 200
    assert "streamvault_streams_queued" in m.text and "streamvault_concurrent_limit" in m.text
    fc = client.get("/monitoring/fleet-cost?servers=cpx41,cpx41&streams_per_server=3", headers=auth)
    assert fc.status_code == 200 and fc.json()["server_count"] == 2 and fc.json()["monthly_total_usd"] > 0
    assert fc.json()["per_broadcast_monthly_usd"] > 0

# ---------- §7 redis interruption: broker falls back to in-process, DB stays truth ----------
def test_broker_without_redis_still_delivers():
    from app.core.broker import broker
    assert broker.using_redis is False  # test env: no redis configured/reachable
    got = []
    unsub = broker.subscribe("test-chan", got.append)
    broker.publish("test-chan", {"type": "x", "n": 1})
    unsub()
    assert got == [{"type": "x", "n": 1}]

# ---------- §8 benchmark: measured, not assumed (skips without a real ffmpeg) ----------
def test_benchmark_measures_real_ffmpeg():
    import shutil
    ff = shutil.which("ffmpeg")
    if not ff:
        try:
            import imageio_ffmpeg; ff = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception: ff = None
    if not ff: pytest.skip("no real ffmpeg binary available")
    from app.services.benchmark import run_benchmark
    res = run_benchmark(profile="720p", streams=1, seconds=5, ffmpeg_bin=ff)
    assert res["frames"] > 0 and res["avg_bitrate_kbps"] > 0, res
    assert res["streams_count"] == 1 and "per-stream cores" in res["notes"]
