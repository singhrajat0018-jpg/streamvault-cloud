import os, time, subprocess, sys, tempfile
import httpx, pytest

# ---------- production config fail-fast (audit C1/C2) ----------
def test_production_validation_blocks_bad_config(monkeypatch):
    from cryptography.fernet import Fernet
    from app.core.config import Settings, validate_for_production
    base = {"STREAMVAULT_ENV": "production", "STREAMVAULT_SECRET_KEY": "x" * 40,
            "STREAMVAULT_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "STREAMVAULT_DATABASE_URL": "postgresql+psycopg2://u:p@db:5432/sv",
            "STREAMVAULT_CORS_ORIGINS": "https://app.example.com", "STREAMVAULT_EMBEDDED_WORKER": "0",
            "STREAMVAULT_FAKE_FFMPEG": "0"}
    for k, v in base.items(): monkeypatch.setenv(k, v)
    validate_for_production(Settings())  # good config passes
    monkeypatch.setenv("STREAMVAULT_FAKE_FFMPEG", "1")
    with pytest.raises(RuntimeError, match="FAKE_FFMPEG"): validate_for_production(Settings())
    monkeypatch.setenv("STREAMVAULT_FAKE_FFMPEG", "0"); monkeypatch.setenv("STREAMVAULT_ENCRYPTION_KEY", "")
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"): validate_for_production(Settings())
    monkeypatch.setenv("STREAMVAULT_ENCRYPTION_KEY", base["STREAMVAULT_ENCRYPTION_KEY"])
    monkeypatch.setenv("STREAMVAULT_CORS_ORIGINS", "*")
    with pytest.raises(RuntimeError, match="CORS"): validate_for_production(Settings())

# ---------- cost engine (9I) ----------
def test_cost_formula_and_estimate():
    from app.services.cost import monthly_gb, estimate
    # spec formula: bits/s * 2,592,000 / 8 / 1e9 ; 6192 kbps -> ~2007 GB/mo
    assert monthly_gb(6192) == pytest.approx(2007.0, rel=0.01)
    est = estimate(instance_type="cpx31", streams=1, video_bitrate_kbps=6000, audio_bitrate_kbps=192, storage_gb=50)
    assert est["egress_usd"] == 0  # 2007 GB < 20 TB included
    assert est["monthly_total_usd"] > est["compute_usd"] > 0
    assert est["per_stream_monthly_usd"] == est["monthly_total_usd"]
    est12 = estimate(instance_type="cpx31", streams=12, video_bitrate_kbps=6000, audio_bitrate_kbps=192, storage_gb=500)
    assert est12["egress_overage_gb"] > 0 and est12["egress_usd"] > 0  # 12 streams exceed included egress
    with pytest.raises(ValueError): estimate(instance_type="nope")

def test_cost_endpoints(client, auth):
    r = client.post("/cloud/quote", headers=auth, json={"instance_type": "cpx31", "streams": 2})
    assert r.status_code == 200 and r.json()["state"] == "PENDING_QUOTE"
    r = client.get("/monitoring/cost-estimate?instance_type=cpx31&streams=1", headers=auth)
    assert r.status_code == 200 and "monthly_gb_per_stream" in r.json()
    r = client.get("/metrics")
    assert r.status_code == 200 and "streamvault_streams_live" in r.text

# ---------- provisioning (9B): confirmation gate, polling, rollback ----------
class FakeProvider:
    name = "fake"; fail_on_poll = False
    def __init__(self): self.created = None; self.deleted = None; self.polls = 0
    def configured(self): return True
    def create_server(self, *, name, server_type, image, ssh_key_ids=None, labels=None):
        self.created = (name, server_type); return {"server": {"id": 123}}
    def get_server(self, sid):
        self.polls += 1
        if self.fail_on_poll: return {"status": "error"}
        return {"status": "running", "ipv4_address": "203.0.113.10"}
    def delete_server(self, sid): self.deleted = sid; return {}

def test_provisioning_gates_and_happy_path():
    from app.services.provisioning import provision, ProvisioningError, quote
    p = FakeProvider()
    with pytest.raises(ProvisioningError):  # no confirm -> nothing created
        provision(p, name="sv", server_type="cpx31", confirm=False, sleep=lambda s: None)
    assert p.created is None
    with pytest.raises(ProvisioningError):  # price mismatch -> nothing created
        provision(p, name="sv", server_type="cpx31", confirm=True, confirm_monthly_usd=1.0, sleep=lambda s: None)
    assert p.created is None
    q = quote(instance_type="cpx31")
    res = provision(p, name="sv", server_type="cpx31", confirm=True, confirm_monthly_usd=q["monthly_total_usd"], sleep=lambda s: None)
    assert res["state"] == "READY" and res["ipv4_address"] == "203.0.113.10" and p.created is not None

def test_provisioning_rollback_on_failure():
    from app.services.provisioning import provision, quote
    p = FakeProvider(); p.fail_on_poll = True
    q = quote(instance_type="cpx31")
    res = provision(p, name="sv", server_type="cpx31", confirm=True, confirm_monthly_usd=q["monthly_total_usd"], sleep=lambda s: None)
    assert res["state"] == "FAILED" and res["rolled_back"] is True and p.deleted == 123

def test_hetzner_client_mocked():
    from app.core.cloud import HetznerProvider
    seen = {}
    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        if request.url.path.endswith("/servers") and request.method == "POST":
            seen["payload"] = request.read()
            return httpx.Response(201, json={"server": {"id": 42, "status": "initializing"}})
        return httpx.Response(200, json={"servers": [{"id": 42}]})
    prov = HetznerProvider(token="test-token", transport=httpx.MockTransport(handler))
    out = prov.create_server(name="sv", server_type="cpx31", image="ubuntu-24.04")
    assert out["server"]["id"] == 42 and seen["auth"] == "Bearer test-token" and b"cpx31" in seen["payload"]
    assert prov.list_servers()[0]["id"] == 42

# ---------- YouTube service (9E) ----------
def test_youtube_status_mapping_and_ingestion():
    from app.integrations.youtube import map_broadcast_status, ingestion_from_stream
    assert map_broadcast_status({"status": {"lifeCycleStatus": "live"}}) == "YOUTUBE_LIVE"
    assert map_broadcast_status({"status": {"lifeCycleStatus": "testing"}}) == "YOUTUBE_TESTING"
    assert map_broadcast_status({"status": {"lifeCycleStatus": "ready"}}) == "INGESTING"
    addr, key = ingestion_from_stream({"cdn": {"ingestionInfo": {"ingestionAddress": "rtmp://x/live2", "streamName": "SECRETKEY"}}})
    assert addr == "rtmp://x/live2" and key == "SECRETKEY"

def test_youtube_exchange_mocked(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid"); monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csecret")
    from app.core.config import Settings
    import app.integrations.youtube as yt
    yt.settings = Settings()
    def handler(request: httpx.Request) -> httpx.Response:
        assert b"grant_type=authorization_code" in request.content or b"authorization_code" in request.content
        return httpx.Response(200, json={"refresh_token": "r1", "access_token": "a1"})
    out = yt.exchange_code("the-code", transport=httpx.MockTransport(handler))
    assert out["refresh_token"] == "r1"

# ---------- worker reliability units (9F) ----------
def test_auth_failure_classifier():
    from app.streaming.worker import classify_ffmpeg_lines, parse_ffmpeg_stats
    assert classify_ffmpeg_lines(["[rtmp] Server error: 403 Forbidden"]) == "auth_failed"
    assert classify_ffmpeg_lines(["Connection to tcp://... failed: Connection refused"]) == "exited"
    assert parse_ffmpeg_stats("frame= 10 fps=30 bitrate=N/A speed=1x") is None

def test_cr_separated_stats_reader():
    """Real FFmpeg separates progress with \\r — the reader must parse it without blocking (audit C5)."""
    from app.streaming.worker import FFmpegWorker
    code = (
        "import sys,time\n"
        "for i in range(1,6):\n"
        "    sys.stderr.write(f'frame={i*30} fps=30.0 bitrate=6000.0kbits/s speed=1x\\r'); sys.stderr.flush(); time.sleep(0.05)\n"
        "time.sleep(0.3)\n"
    )
    got = []
    w = FFmpegWorker("cr-test", lambda st: got.append(st), lambda rc, lines: None, lambda l, m: None)
    w.start([sys.executable, "-c", code])
    deadline = time.time() + 5
    while time.time() < deadline and len(got) < 5: time.sleep(0.05)
    w.stop()
    assert len(got) >= 5 and got[-1]["frames"] == 150 and w.output_state == "OUTPUT_ACTIVE"

# ---------- alerts + backup (9M/9K) ----------
def test_alerts_detect_failed_stream(client, auth):
    from tests.conftest import upload_media, make_playlist
    m = upload_media(client, auth, "alert.mp4"); pid = make_playlist(client, auth, [m["id"]], name="AlertPL")
    r = client.post("/streams", headers=auth, json={"name": "AlertMe", "source_mode": "playlist", "playlist_id": pid,
                 "destination": {"ingest_url": "rtmps://a.rtmp.youtube.com/live2", "stream_key": "k"}})
    sid = r.json()["id"]
    from app.core.database import SessionLocal
    from app.models import Stream
    from app.services.alerts import evaluate_alerts
    db = SessionLocal(); s = db.get(Stream, sid); s.desired_state = "RUNNING"; s.state = "FAILED"; s.last_error = "boom"; db.commit()
    alerts = evaluate_alerts(db); db.close()
    assert any(a["kind"] == "stream_failed" and a["stream_id"] == sid for a in alerts)
    r = client.get("/monitoring/alerts", headers=auth); assert r.status_code == 200

def test_backup_sqlite_roundtrip(tmp_path):
    from app.services.backup import create_backup, verify_sqlite_snapshot
    from app.core.config import settings
    out = create_backup(db_url=settings.database_url, out_dir=str(tmp_path), retention=2)
    assert os.path.getsize(out["path"]) > 0
    v = verify_sqlite_snapshot(out["path"])
    assert v["ok"] and v["streams"] >= 0 and v["tables"] >= 5
    # retention: second backup keeps pruning working
    out2 = create_backup(db_url=settings.database_url, out_dir=str(tmp_path), retention=1)
    files = [f for f in os.listdir(tmp_path) if f.startswith("streamvault-")]
    assert len(files) == 1 and os.path.basename(out2["path"]) in files
