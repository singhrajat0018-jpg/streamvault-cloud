"""Phase 2 local-runtime tests: SQLite hardening, Alembic startup, ProgramData
paths, local secrets, binary resolution, local-pc profile validation.
Windows-specific assertions (DPAPI) run only on win32 and are labelled as such."""
import os, sqlite3, sys
import pytest

@pytest.fixture
def temp_engine(tmp_path, monkeypatch):
    from app.core.database import reconfigure_engine
    from app.core.config import settings
    orig_url = settings.database_url
    url = "sqlite:///" + str(tmp_path / "t.db").replace("\\", "/")
    monkeypatch.setattr(settings, "database_url", url)
    reconfigure_engine(url)
    yield url, tmp_path
    reconfigure_engine(orig_url)
    monkeypatch.setattr(settings, "database_url", orig_url)

def _pragma(name):
    from app.core.database import engine
    from sqlalchemy import text
    with engine.connect() as c:
        return c.execute(text(f"PRAGMA {name}")).scalar()

def test_sqlite_pragmas_wal_fk_busytimeout(temp_engine):
    assert str(_pragma("journal_mode")).lower() == "wal"
    assert _pragma("foreign_keys") == 1
    assert _pragma("busy_timeout") >= 5000

def test_sqlite_foreign_keys_enforced(temp_engine):
    from app.core.database import init_db, SessionLocal, integrity_check
    init_db(backups_dir=str(temp_engine[1] / "backups"))
    assert integrity_check()["ok"]
    from app.models import Stream
    from sqlalchemy.exc import IntegrityError
    db = SessionLocal()
    db.add(Stream(owner_id="nonexistent-user", name="orphan"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.close()

def test_migration_startup_fresh_preserves_data_and_backs_up(temp_engine):
    from app.core.database import init_db, SessionLocal, engine
    from sqlalchemy import text
    _, tmp = temp_engine
    info = init_db(backups_dir=str(tmp / "backups"))
    assert info["integrity"]["ok"]
    with engine.connect() as c:
        ver = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
        tables = {r[0] for r in c.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
    assert ver == "0003"
    assert {"users", "streams", "streaming_workers", "cloud_servers", "scale_requests"} <= tables
    # seed data, then simulate a service restart: migrations re-run idempotently
    from app.models import User, Stream
    db = SessionLocal()
    u = User(email="keep@example.com", password_hash="x"); db.add(u); db.commit()
    s = Stream(owner_id=u.id, name="KeepMe"); db.add(s); db.commit(); db.close()
    info2 = init_db(backups_dir=str(tmp / "backups"))
    assert info2["backup"] and os.path.isfile(info2["backup"])  # pre-upgrade backup taken
    db = SessionLocal()
    assert db.query(User).filter(User.email == "keep@example.com").count() == 1
    assert db.query(Stream).filter(Stream.name == "KeepMe").count() == 1
    db.close()

def test_migration_mid_era_schema_converges_to_head(tmp_path, monkeypatch):
    """A DB stamped at 0002 with pre-Phase9 streams/workers tables must gain the
    0003 columns/tables (the object-level idempotency fix), losing no rows."""
    from app.core.database import reconfigure_engine, init_db
    from app.core import database as _dbmod
    from app.core.config import settings
    from sqlalchemy import text
    dbfile = tmp_path / "mid.db"
    conn = sqlite3.connect(str(dbfile))
    conn.executescript(
        "CREATE TABLE streams (id TEXT PRIMARY KEY, owner_id TEXT);"
        "CREATE TABLE streaming_workers (id TEXT PRIMARY KEY, stream_id TEXT);"
        "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY);"
        "INSERT INTO alembic_version VALUES ('0002');"
        "INSERT INTO streams VALUES ('s1', 'u1');"
    )
    conn.commit(); conn.close()
    orig = settings.database_url
    url = "sqlite:///" + str(dbfile).replace("\\", "/")
    monkeypatch.setattr(settings, "database_url", url)
    reconfigure_engine(url)
    try:
        init_db(backups_dir=str(tmp_path / "backups"))
        with _dbmod.engine.connect() as c:
            cols = {r[1] for r in c.execute(text("PRAGMA table_info(streams)"))}
            wcols = {r[1] for r in c.execute(text("PRAGMA table_info(streaming_workers)"))}
            ver = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
            kept = c.execute(text("SELECT owner_id FROM streams WHERE id='s1'")).scalar()
        assert {"assigned_server_id", "queued_at", "reserved_cpu_cores"} <= cols
        assert "server_id" in wcols
        assert ver == "0003" and kept is not None
    finally:
        reconfigure_engine(orig)
        monkeypatch.setattr(settings, "database_url", orig)

def test_migration_downgrade_then_upgrade_preserves_streams(temp_engine):
    """Rollback procedure evidence: downgrade 0003→0002→head keeps stream rows."""
    from app.core.database import init_db, SessionLocal
    from app.core.config import settings
    tmp = temp_engine[1]
    init_db(backups_dir=str(tmp / "backups"))
    from app.models import User, Stream
    db = SessionLocal(); u = User(email="rb@example.com", password_hash="x"); db.add(u); db.commit()
    db.add(Stream(owner_id=u.id, name="RollbackKeep")); db.commit(); db.close()
    from alembic.config import Config
    from alembic import command
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(); cfg.set_main_option("script_location", os.path.join(backend_dir, "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.downgrade(cfg, "0002")
    info = init_db(backups_dir=str(tmp / "backups"))  # upgrade back to head
    assert info["integrity"]["ok"]
    db = SessionLocal(); assert db.query(Stream).filter(Stream.name == "RollbackKeep").count() == 1; db.close()

def test_local_paths_tree(tmp_path):
    from app.core.paths import LocalPaths
    lp = LocalPaths(root=str(tmp_path / "data")).ensure()
    for sub in LocalPaths.SUBDIRS:
        assert os.path.isdir(lp.p(*sub.split("/"))), sub
    assert lp.database_path.endswith(os.path.join("database", "streamvault.db"))

def test_data_root_env_override(monkeypatch, tmp_path):
    from app.core.paths import data_root
    monkeypatch.setenv("STREAMVAULT_DATA_ROOT", str(tmp_path / "root"))
    assert data_root() == os.path.abspath(str(tmp_path / "root"))

def test_binary_resolution_never_user_profile(tmp_path):
    from app.core.paths import resolve_binary
    assert resolve_binary(sys.executable) == os.path.abspath(sys.executable)
    tools = tmp_path / "tools"; tools.mkdir()
    fake = tools / ("ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg")
    fake.write_bytes(b"")
    assert resolve_binary("ffmpeg", tools_dir=str(tools)) == str(fake)
    assert resolve_binary("definitely-not-a-real-binary-xyz") == ""
    assert resolve_binary("") == ""

@pytest.mark.skipif(not sys.platform.startswith("win"), reason="DPAPI is Windows-only (executed on win32)")
def test_dpapi_roundtrip_and_wrapped_storage(tmp_path):
    """REAL Windows DPAPI execution (machine-scope): wrapped secrets must not be
    readable as plaintext from the file, and must roundtrip."""
    from app.core.secrets_store import dpapi_protect, dpapi_unprotect, LocalSecretStore
    blob = dpapi_protect(b"hello-secret")
    assert blob != b"hello-secret" and dpapi_unprotect(blob) == b"hello-secret"
    store = LocalSecretStore(str(tmp_path / "secrets"))
    vals = store.load_all()
    raw = open(store._path("app_secret"), encoding="utf-8").read()
    assert raw.startswith("dpapi1:") and vals["app_secret"] not in raw

def test_secret_generation_persists_and_fernet_valid(tmp_path, monkeypatch):
    monkeypatch.setenv("STREAMVAULT_SECRET_DPAPI", "0")  # plaintext path: portable assertion
    from app.core.secrets_store import LocalSecretStore
    from cryptography.fernet import Fernet
    store = LocalSecretStore(str(tmp_path / "secrets"))
    first = store.load_all()
    second = LocalSecretStore(str(tmp_path / "secrets")).load_all()
    assert first == second  # never regenerated
    Fernet(first["encryption_key"].encode())  # valid Fernet key
    assert len(first["app_secret"]) == 96 and len(first["local_auth"]) == 96

def test_local_profile_validation(monkeypatch):
    from app.core.config import Settings, validate_for_local
    base = {"STREAMVAULT_PROFILE": "local-pc", "STREAMVAULT_DATABASE_URL": "sqlite:///./x.db",
            "STREAMVAULT_STORAGE_BACKEND": "local", "STREAMVAULT_REDIS_URL": "",
            "STREAMVAULT_FAKE_FFMPEG": "0", "STREAMVAULT_FFMPEG_BIN": sys.executable,
            "STREAMVAULT_FFPROBE_BIN": sys.executable}
    for k, v in base.items(): monkeypatch.setenv(k, v)
    validate_for_local(Settings())  # good local config passes
    monkeypatch.setenv("STREAMVAULT_FAKE_FFMPEG", "1")
    with pytest.raises(RuntimeError, match="FAKE_FFMPEG"): validate_for_local(Settings())
    monkeypatch.setenv("STREAMVAULT_FAKE_FFMPEG", "0")
    monkeypatch.setenv("STREAMVAULT_FFMPEG_BIN", "ffmpeg")
    with pytest.raises(RuntimeError, match="absolute"): validate_for_local(Settings())
    monkeypatch.setenv("STREAMVAULT_FFMPEG_BIN", sys.executable)
    monkeypatch.setenv("STREAMVAULT_DATABASE_URL", "postgresql+psycopg2://u:p@db/sv")
    with pytest.raises(RuntimeError, match="SQLite"): validate_for_local(Settings())

def test_lazy_fernet_picks_up_applied_local_key(monkeypatch):
    from app.core.config import settings
    from app.core.security import encrypt_secret, decrypt_secret
    from cryptography.fernet import Fernet
    orig = settings.encryption_key
    new_key = Fernet.generate_key().decode()
    try:
        settings.apply_local_secrets(encryption_key=new_key)
        enc = encrypt_secret("stream-key-material")
        assert decrypt_secret(enc) == "stream-key-material"
        assert Fernet(new_key).decrypt(enc.encode()).decode() == "stream-key-material"
    finally:
        settings.encryption_key = orig

def test_init_local_runtime_end_to_end(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.core.local_runtime import init_local_runtime
    from app.core.database import reconfigure_engine, init_db, SessionLocal
    from app.services.storage import storage
    orig = {"url": settings.database_url, "storage_dir": settings.local_storage_dir,
            "root": storage.root, "backend": storage.backend,
            "secret": settings.secret_key, "enc": settings.encryption_key,
            "profile": settings.profile, "ffmpeg": settings.ffmpeg_bin, "ffprobe": settings.ffprobe_bin}
    root = tmp_path / "ProgramData" / "StreamVault"
    monkeypatch.setenv("STREAMVAULT_PROFILE", "local-pc")
    monkeypatch.setenv("STREAMVAULT_DATA_ROOT", str(root))
    monkeypatch.delenv("STREAMVAULT_DATABASE_URL", raising=False)
    monkeypatch.delenv("STREAMVAULT_REDIS_URL", raising=False)
    monkeypatch.setenv("STREAMVAULT_SECRET_DPAPI", "0")
    monkeypatch.setattr(settings, "profile", "local-pc")
    monkeypatch.setattr(settings, "fake_ffmpeg", False)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "redis_url", "")
    monkeypatch.setattr(settings, "ffmpeg_bin", sys.executable)
    monkeypatch.setattr(settings, "ffprobe_bin", sys.executable)
    monkeypatch.setattr(settings, "local_storage_dir", orig["storage_dir"])
    try:
        info = init_local_runtime()
        assert info["local"] and info["data_root"] == str(root)
        assert storage.root == str(root / "media" / "videos")
        # secrets persisted unrevealed in info, and identical on second store load
        assert set(info["secrets"]) == {"app_secret", "encryption_key", "local_auth"}
        from app.core.security import encrypt_secret, decrypt_secret
        assert decrypt_secret(encrypt_secret("k")) == "k"  # applied Fernet works
        init_db(backups_dir=str(root / "backups"))  # creates the SQLite file via migrations
        assert os.path.isfile(str(root / "database" / "streamvault.db"))
        from app.models import User
        db = SessionLocal(); db.add(User(email="local@example.com", password_hash="x")); db.commit(); db.close()
        # restart: secrets NOT regenerated, data preserved
        first_secret = settings.secret_key
        init_local_runtime()
        assert settings.secret_key == first_secret
        db = SessionLocal(); assert db.query(User).filter(User.email == "local@example.com").count() == 1; db.close()
        assert decrypt_secret(encrypt_secret("still-works")) == "still-works"
    finally:
        # Direct assignment (NOT monkeypatch.setattr): these attrs were mutated by
        # init_local_runtime itself, so recording them now would make monkeypatch
        # "restore" the temp values at teardown and poison later tests.
        reconfigure_engine(orig["url"])
        settings.database_url = orig["url"]
        settings.secret_key = orig["secret"]
        settings.encryption_key = orig["enc"]
        settings.local_storage_dir = orig["storage_dir"]
        storage.backend = orig["backend"]; storage.root = orig["root"]
        os.makedirs(storage.root, exist_ok=True)
