"""Phase 3 Windows-service tests.

- Unit tests run everywhere (loopback binding invariant, status holder,
  service.json config injection).
- Windows-only tests EXECUTE real win32 behavior on this platform: ACL
  application via icacls and a real service-core subprocess (console mode)
  answering authenticated loopback HTTP. SCM install/start/stop/uninstall is
  an elevated spike executed manually via infrastructure/windows/*.ps1 —
  deliberately NOT inside pytest (requires elevation + mutates the OS).
"""
import json, os, socket, subprocess, sys, time, urllib.request
import pytest

def _free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def test_service_core_binds_loopback_only():
    from app.service_core import StreamVaultServiceCore
    core = StreamVaultServiceCore(api_port=8765)
    assert core.api_host == "127.0.0.1"
    assert core.api_port == 8765

def test_service_status_holder():
    from app.core.service_status import set_status, get_status
    st = set_status("RUNNING", api="127.0.0.1:8000", mode="test")
    assert st["state"] == "RUNNING" and st["started_at"] and get_status()["api"] == "127.0.0.1:8000"

def test_apply_service_config_reads_service_json(tmp_path, monkeypatch):
    from app.service_main import _apply_service_config
    cfgdir = tmp_path / "config"; cfgdir.mkdir(parents=True)
    (cfgdir / "service.json").write_text(json.dumps(
        {"ffmpeg_bin": str(tmp_path / "ffmpeg.exe"), "api_port": 9123}), encoding="utf-8")
    monkeypatch.setenv("STREAMVAULT_DATA_ROOT", str(tmp_path))
    for k in ("STREAMVAULT_FFMPEG_BIN", "STREAMVAULT_API_PORT", "STREAMVAULT_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    _apply_service_config()
    assert os.environ["STREAMVAULT_FFMPEG_BIN"].endswith("ffmpeg.exe")
    assert os.environ["STREAMVAULT_API_PORT"] == "9123"
    assert os.environ["STREAMVAULT_PROFILE"] == "local-pc"

@pytest.mark.skipif(not sys.platform.startswith("win"), reason="icacls is Windows-only")
def test_windows_acl_applies_on_tmp_tree(tmp_path):
    """EXECUTED on Windows: real icacls grants on a temp tree."""
    from app.core.windows_acl import apply_programdata_acls
    root = tmp_path / "StreamVault"; (root / "secrets").mkdir(parents=True); (root / "media").mkdir()
    (root / "secrets" / "local_auth.key").write_text("x")
    res = apply_programdata_acls(str(root))
    # The NT SERVICE\StreamVault virtual account only resolves after SCM
    # `sc create` references it (installer order). Pre-install, that single
    # grant legitimately fails; every other grant must succeed. Post-install
    # (after the Phase 3 spike) all grants succeed.
    acct = [r for r in res["results"] if any("NT SERVICE" in a for a in r["args"])]
    other = [r for r in res["results"] if r not in acct]
    assert all(r["rc"] == 0 for r in other), other
    assert acct and acct[0]["rc"] in (0, 1332), acct  # 1332 = account not found (service not yet created)

@pytest.mark.skipif(not sys.platform.startswith("win"), reason="service subprocess test is Windows-only")
def test_service_core_console_subprocess_health_and_status(tmp_path):
    """EXECUTED on Windows: real service-core subprocess (console mode — the
    same core the SCM service hosts) serves authenticated loopback HTTP with
    a local-pc profile and a temp ProgramData root. No PostgreSQL/Redis/S3."""
    port = _free_port()
    root = tmp_path / "StreamVault"
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ)
    env.update({"STREAMVAULT_PROFILE": "local-pc", "STREAMVAULT_DATA_ROOT": str(root),
                "STREAMVAULT_FFMPEG_BIN": sys.executable, "STREAMVAULT_FFPROBE_BIN": sys.executable,
                "STREAMVAULT_FAKE_FFMPEG": "0", "STREAMVAULT_EMBEDDED_WORKER": "0",
                "STREAMVAULT_API_PORT": str(port), "STREAMVAULT_STORAGE_BACKEND": "local",
                "PYTHONPATH": backend})
    env.pop("STREAMVAULT_DATABASE_URL", None); env.pop("STREAMVAULT_REDIS_URL", None)
    proc = subprocess.Popen([sys.executable, "-m", "app.service_main", "--console"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        health = None
        for _ in range(80):
            if proc.poll() is not None: break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                    health = json.loads(r.read()); break
            except Exception: time.sleep(0.5)
        assert health and health["status"] == "ok", "service core did not become healthy"
        # authenticated /service/status: register then query
        req = urllib.request.Request(f"http://127.0.0.1:{port}/auth/register",
            data=json.dumps({"email": "svc@example.com", "password": "password123"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r: tok = json.loads(r.read())["access_token"]
        req2 = urllib.request.Request(f"http://127.0.0.1:{port}/service/status",
            headers={"Authorization": f"Bearer {tok}"})
        with urllib.request.urlopen(req2, timeout=5) as r: st = json.loads(r.read())
        assert st["state"] == "RUNNING" and st["api"] == f"127.0.0.1:{port}" and st["profile"] == "local-pc", st
        # status file mirrored under the data root
        status_file = root / "runtime" / "service-status.json"
        assert status_file.is_file() and json.loads(status_file.read_text())["state"] == "RUNNING"
        # loopback-only: the LAN address of this machine must NOT answer
        lan_ip = socket.gethostbyname(socket.gethostname())
        if lan_ip != "127.0.0.1":
            with pytest.raises(Exception):
                urllib.request.urlopen(f"http://{lan_ip}:{port}/health", timeout=2)
    finally:
        proc.terminate()
        try: proc.wait(timeout=20)
        except Exception: proc.kill(); proc.wait(timeout=10)
    assert (root / "database" / "streamvault.db").is_file()
