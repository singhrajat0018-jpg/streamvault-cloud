"""Local-runtime initialization (Phase 2) — the single startup sequence the
future Windows service (Phase 3) will call. Safe to call in any profile:
- cloud/development: no-op except returning the resolved profile (existing
  behavior, existing tests untouched);
- local-pc: create ProgramData tree, load-or-generate local secrets and apply
  them, point SQLite + media storage at the data root, validate the profile.

Order matters: secrets applied BEFORE init_db()/any credential use; engine
rebound BEFORE migrations. Never logs secret values.
"""
import logging, os
from .config import settings, validate_for_local
from .paths import LocalPaths, local_database_url, installer_tools_dir, resolve_binary

log = logging.getLogger("streamvault.local_runtime")

_initialized = False

def init_local_runtime() -> dict:
    global _initialized
    profile = settings.resolved_profile()
    info = {"profile": profile, "local": settings.is_local_pc(), "initialized": _initialized}
    if not settings.is_local_pc():
        return info
    validate_for_local()
    paths = LocalPaths().ensure()
    info["data_root"] = paths.root

    from .secrets_store import LocalSecretStore
    store = LocalSecretStore(paths.secrets_dir)
    secrets = store.load_all()
    settings.apply_local_secrets(app_secret=secrets["app_secret"], encryption_key=secrets["encryption_key"])
    info["secrets"] = sorted(secrets.keys())  # names only — never values

    # Database: respect an explicit STREAMVAULT_DATABASE_URL; otherwise the
    # ProgramData SQLite file. Rebind before migrations run.
    from . import database as _db
    explicit = os.environ.get("STREAMVAULT_DATABASE_URL", "").strip()
    if not explicit:
        settings.database_url = local_database_url(paths.root)
    _db.reconfigure_engine(settings.database_url)
    info["database_url"] = settings.database_url

    # Media storage: local backend rooted at <data>/media/videos.
    from ..services.storage import storage
    storage.reconfigure(paths.media_root)
    info["media_root"] = paths.media_root

    # FFmpeg/ffprobe: resolve to validated absolute paths when configured as
    # bare names via the tools dir; absolute configured paths pass through.
    tools = settings.tools_dir or installer_tools_dir()
    for attr in ("ffmpeg_bin", "ffprobe_bin"):
        cur = getattr(settings, attr)
        if not os.path.isabs(cur):
            resolved = resolve_binary(cur, tools_dir=tools)
            if resolved: setattr(settings, attr, resolved)
    info["ffmpeg_bin"] = settings.ffmpeg_bin
    info["ffprobe_bin"] = settings.ffprobe_bin
    info["tools_dir"] = tools or None
    info["initialized"] = True
    _initialized = True
    log.info("local runtime initialized data_root=%s profile=%s", paths.root, profile)
    return info
