"""Local-runtime filesystem layout (Phase 2).

Single resolver for every persistent path. Rules:
- Production local installs live under C:\\ProgramData\\StreamVault (never the
  install directory, never a cwd-relative path, never a user profile).
- STREAMVAULT_DATA_ROOT overrides the root (tests, portable dev).
- Non-Windows dev falls back to ./data under the cwd (cloud/dev unchanged).
"""
import os, platform

def data_root() -> str:
    env = os.environ.get("STREAMVAULT_DATA_ROOT", "").strip()
    if env: return os.path.abspath(env)
    if platform.system() == "Windows":
        return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "StreamVault")
    return os.path.abspath(os.path.join(os.getcwd(), "data"))

def local_database_url(root: str | None = None) -> str:
    path = os.path.join(root or data_root(), "database", "streamvault.db")
    return "sqlite:///" + path.replace("\\", "/")

class LocalPaths:
    """The ProgramData tree (spec §7). Created idempotently; never deletes user data."""
    SUBDIRS = ("database", "logs", "backups", "config", "secrets", "runtime",
               "media/videos", "media/playlists", "media/thumbnails", "media/temporary", "streams")
    def __init__(self, root: str | None = None):
        self.root = os.path.abspath(root or data_root())
    def p(self, *parts) -> str: return os.path.join(self.root, *parts)
    @property
    def database_path(self) -> str: return self.p("database", "streamvault.db")
    @property
    def media_root(self) -> str: return self.p("media", "videos")
    @property
    def secrets_dir(self) -> str: return self.p("secrets")
    @property
    def backups_dir(self) -> str: return self.p("backups")
    @property
    def logs_dir(self) -> str: return self.p("logs")
    @property
    def config_dir(self) -> str: return self.p("config")
    def ensure(self) -> "LocalPaths":
        for sub in self.SUBDIRS:
            os.makedirs(self.p(*sub.split("/")), exist_ok=True)
        return self

def is_absolute_path(p: str) -> bool:
    return bool(p) and os.path.isabs(p)

def resolve_binary(name_or_path: str, *, tools_dir: str = "") -> str:
    """Resolve an FFmpeg/FFprobe executable to a validated absolute path.

    Order: explicit absolute path → <tools_dir>/<name>(.exe) → PATH lookup
    (dev/cloud only; the local profile rejects bare names at validation time).
    Returns "" when nothing exists. NEVER consults user-profile locations
    such as imageio-ffmpeg installs — a service account cannot rely on them.
    """
    import shutil
    name = (name_or_path or "").strip()
    if not name: return ""
    exe = name if platform.system() != "Windows" or name.lower().endswith(".exe") else name + ".exe"
    if os.path.isabs(name):
        return name if os.path.isfile(name) else ""
    if tools_dir:
        cand = os.path.join(tools_dir, exe)
        if os.path.isfile(cand): return cand
        cand2 = os.path.join(tools_dir, name)
        if os.path.isfile(cand2): return cand2
    found = shutil.which(name)
    return os.path.abspath(found) if found else ""

def installer_tools_dir() -> str:
    """Where the (Phase 10) installer will bundle ffmpeg/ffprobe:
    <install>/tools — derived from STREAMVAULT_TOOLS_DIR or sibling of the
    backend package. Empty means 'not bundled yet' (never claimed otherwise)."""
    env = os.environ.get("STREAMVAULT_TOOLS_DIR", "").strip()
    if env: return os.path.abspath(env)
    backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cand = os.path.join(os.path.dirname(backend_dir), "tools")
    return cand if os.path.isdir(cand) else ""
