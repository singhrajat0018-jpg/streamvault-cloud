import os, pytest
from cryptography.fernet import Fernet
from app.core.config import Settings, validate_for_altare_cloud

_TOUCHED = {"STREAMVAULT_PROFILE", "STREAMVAULT_ENV", "STREAMVAULT_SECRET_KEY",
            "STREAMVAULT_ENCRYPTION_KEY", "STREAMVAULT_DATABASE_URL",
            "STREAMVAULT_FAKE_FFMPEG", "STREAMVAULT_EMBEDDED_WORKER",
            "STREAMVAULT_LOCAL_STORAGE_DIR", "STREAMVAULT_STORAGE_BACKEND"}

@pytest.fixture(autouse=True)
def _hermetic_env():
    saved = {k: os.environ.get(k) for k in _TOUCHED}
    yield
    for k in _TOUCHED:
        if saved[k] is None: os.environ.pop(k, None)
        else: os.environ[k] = saved[k]

def _env(**kw):
    for k, v in kw.items():
        if v is None: os.environ.pop(k, None)
        else: os.environ[k] = v

def _mk(**overrides):
    base = {"STREAMVAULT_PROFILE": "altare-cloud", "STREAMVAULT_ENV": "production",
            "STREAMVAULT_SECRET_KEY": "x" * 40,
            "STREAMVAULT_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "STREAMVAULT_DATABASE_URL": "sqlite:////data/streamvault.db",
            "STREAMVAULT_LOCAL_STORAGE_DIR": "/data/media",
            "STREAMVAULT_FAKE_FFMPEG": "0", "STREAMVAULT_EMBEDDED_WORKER": "0"}
    base.update(overrides)
    return base

def test_profile_resolution(monkeypatch):
    from app.core.config import Settings as S
    # explicit wins over production fallback
    for env, expected in [("altare-cloud", "altare-cloud"), ("altare", "altare-cloud"),
                          ("production", "cloud"), ("local-pc", "local-pc")]:
        monkeypatch.setenv("STREAMVAULT_PROFILE", env)
        monkeypatch.setenv("STREAMVAULT_ENV", "production")
        assert S().resolved_profile() == expected, env
    # no explicit profile + production -> cloud
    monkeypatch.delenv("STREAMVAULT_PROFILE", raising=False)
    monkeypatch.setenv("STREAMVAULT_ENV", "production")
    assert S().resolved_profile() == "cloud"

def test_validation_pass():
    _env(**_mk()); validate_for_altare_cloud(Settings())

def test_rejects_sqlite_outside_data():
    _env(**_mk(STREAMVAULT_DATABASE_URL="sqlite:///./streamvault.db"))
    with pytest.raises(RuntimeError, match="/data"): validate_for_altare_cloud(Settings())

def test_rejects_fake_ffmpeg():
    _env(**_mk(STREAMVAULT_FAKE_FFMPEG="1"))
    with pytest.raises(RuntimeError, match="FAKE_FFMPEG"): validate_for_altare_cloud(Settings())

def test_rejects_weak_secret():
    _env(**_mk(STREAMVAULT_SECRET_KEY="short"))
    with pytest.raises(RuntimeError, match="SECRET_KEY"): validate_for_altare_cloud(Settings())

def test_rejects_bad_fernet():
    _env(**_mk(STREAMVAULT_ENCRYPTION_KEY="not-a-fernet-key!!!"))
    with pytest.raises(RuntimeError, match="Fernet"): validate_for_altare_cloud(Settings())

def test_rejects_embedded_worker():
    _env(**_mk(STREAMVAULT_EMBEDDED_WORKER="1"))
    with pytest.raises(RuntimeError, match="EMBEDDED_WORKER"): validate_for_altare_cloud(Settings())

def test_altare_production_validation_is_one_call(monkeypatch):
    # main.py / worker_main call validate_for_production(); altare-cloud must be covered there
    _env(**_mk())
    from app.core.config import validate_for_production
    validate_for_production(Settings())  # includes altare-cloud sub-validation
    _env(**_mk(STREAMVAULT_DATABASE_URL="sqlite:///./bad.db"))
    with pytest.raises(RuntimeError): validate_for_production(Settings())
