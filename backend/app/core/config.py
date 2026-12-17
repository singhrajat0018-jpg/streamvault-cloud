import os
from dataclasses import dataclass, field

def _int(k, d):
    try: return int(os.environ.get(k, d))
    except Exception: return d

@dataclass
class Settings:
    env: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_ENV", "development"))
    secret_key: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_SECRET_KEY", "dev-secret-change-in-production-please"))
    encryption_key: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_ENCRYPTION_KEY", ""))
    database_url: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_DATABASE_URL", "sqlite:///./streamvault.db"))
    redis_url: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_REDIS_URL", ""))
    access_token_minutes: int = field(default_factory=lambda: _int("STREAMVAULT_ACCESS_MINUTES", 60))
    storage_backend: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_STORAGE_BACKEND", "local"))
    local_storage_dir: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_LOCAL_STORAGE_DIR", "./data/media"))
    s3_bucket: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_S3_BUCKET", "streamvault-media"))
    s3_endpoint: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_S3_ENDPOINT", ""))
    ffmpeg_bin: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_FFMPEG_BIN", "ffmpeg"))
    ffprobe_bin: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_FFPROBE_BIN", "ffprobe"))
    fake_ffmpeg: bool = field(default_factory=lambda: os.environ.get("STREAMVAULT_FAKE_FFMPEG", "0") == "1")
    encoder: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_ENCODER", "libx264"))
    cors_origins: list = field(default_factory=lambda: [o.strip() for o in os.environ.get("STREAMVAULT_CORS_ORIGINS", "*").split(",") if o.strip()])
    # Phase 9 multi-stream: initial/default global concurrent-stream limit is 5.
    # Runtime admin override (SystemSetting "max_concurrent_streams") wins over this env default.
    max_concurrent_streams: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_CONCURRENT_STREAMS", 5))
    max_resolution: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_MAX_RESOLUTION", "1080p"))
    max_upload_mb: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_UPLOAD_MB", 2048))
    max_storage_gb: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_STORAGE_GB", 100))
    max_bitrate_kbps: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_BITRATE_KBPS", 12000))
    log_retention_days: int = field(default_factory=lambda: _int("STREAMVAULT_LOG_RETENTION_DAYS", 30))
    worker_id: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_WORKER_ID", ""))
    lease_seconds: int = field(default_factory=lambda: _int("STREAMVAULT_LEASE_SECONDS", 30))
    # --- Phase 9FR reliability / observability ---
    stall_seconds: int = field(default_factory=lambda: _int("STREAMVAULT_STALL_SECONDS", 45))
    max_restarts_per_hour: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_RESTARTS_PER_HOUR", 10))
    restart_cooldown_seconds: int = field(default_factory=lambda: _int("STREAMVAULT_RESTART_COOLDOWN_SECONDS", 300))
    alert_webhook_url: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_ALERT_WEBHOOK_URL", ""))
    # --- Phase 9B cloud / 9E youtube / 9I budget ---
    hcloud_token: str = field(default_factory=lambda: os.environ.get("HCLOUD_TOKEN", ""))
    hcloud_ssh_key_id: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_HCLOUD_SSH_KEY_ID", ""))
    google_client_id: str = field(default_factory=lambda: os.environ.get("GOOGLE_CLIENT_ID", ""))
    google_client_secret: str = field(default_factory=lambda: os.environ.get("GOOGLE_CLIENT_SECRET", ""))
    google_redirect_uri: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/integrations/youtube/callback"))
    monthly_budget_usd: float = field(default_factory=lambda: float(os.environ.get("STREAMVAULT_MONTHLY_BUDGET_USD", "0") or 0))
    backup_dir: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_BACKUP_DIR", "./backups"))
    backup_retention: int = field(default_factory=lambda: _int("STREAMVAULT_BACKUP_RETENTION", 7))
    # --- Phase 9 multi-stream autoscaling ---
    # Safety headroom: only this fraction of a server's CPU/RAM/network is placable.
    capacity_headroom: float = field(default_factory=lambda: float(os.environ.get("STREAMVAULT_CAPACITY_HEADROOM", "0.8") or 0.8))
    server_stale_seconds: int = field(default_factory=lambda: _int("STREAMVAULT_SERVER_STALE_SECONDS", 45))
    # Local implicit worker-server capacity overrides (0 = auto-detect host).
    local_server_vcpu: float = field(default_factory=lambda: float(os.environ.get("STREAMVAULT_SERVER_VCPU", "0") or 0))
    local_server_ram_gb: float = field(default_factory=lambda: float(os.environ.get("STREAMVAULT_SERVER_RAM_GB", "0") or 0))
    local_server_slots: int = field(default_factory=lambda: _int("STREAMVAULT_SERVER_MAX_SLOTS", 0))  # 0 = effective global limit
    local_server_egress_mbps: float = field(default_factory=lambda: float(os.environ.get("STREAMVAULT_SERVER_EGRESS_MBPS", "0") or 0))  # 0 = unbounded-ish default in capacity svc
    local_server_disk_mbps: float = field(default_factory=lambda: float(os.environ.get("STREAMVAULT_SERVER_DISK_MBPS", "0") or 0))
    # Autoscaling: NEVER auto-provision paid resources silently. When True AND a budget is set,
    # a PENDING_APPROVAL request is still created first; provisioning requires an admin approval
    # (or this flag plus an in-budget quote, decided explicitly by the operator who enabled it).
    auto_provision: bool = field(default_factory=lambda: os.environ.get("STREAMVAULT_AUTO_PROVISION", "0") == "1")
    scale_instance_type: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_SCALE_INSTANCE_TYPE", "cpx41"))
    monthly_egress_budget_gb: float = field(default_factory=lambda: float(os.environ.get("STREAMVAULT_MONTHLY_EGRESS_BUDGET_GB", "0") or 0))  # 0 = per-server included only
    worker_token: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_WORKER_TOKEN", ""))  # shared secret workers present when registering/heartbeating (TLS still required in prod)
    # --- Phase 2 local-pc profile ---
    profile: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_PROFILE", ""))  # local-pc | cloud | development (derived when empty)
    tools_dir: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_TOOLS_DIR", ""))

    def resolved_profile(self) -> str:
        """local-pc | cloud | development. Explicit env wins; production implies
        cloud; anything else is development (existing single-host dev mode)."""
        p = (self.profile or "").strip().lower()
        if p in ("local-pc", "localpc", "pc"): return "local-pc"
        if p in ("altare-cloud", "altare"): return "altare-cloud"
        if p in ("cloud", "production"): return "cloud"
        if p: return p
        return "cloud" if self.env == "production" else "development"

    def is_local_pc(self) -> bool: return self.resolved_profile() == "local-pc"

    def is_altare_cloud(self) -> bool: return self.resolved_profile() == "altare-cloud"

    def apply_local_secrets(self, *, app_secret: str = "", encryption_key: str = "") -> None:
        """Install generated local secrets (Phase 2). Called by local-runtime
        init BEFORE any credential use; security._fernet is lazy so the new
        Fernet key takes effect immediately."""
        if app_secret: self.secret_key = app_secret
        if encryption_key: self.encryption_key = encryption_key

    def fernet_key(self) -> str:
        if self.encryption_key:
            return self.encryption_key
        # DEV-ONLY deterministic fallback so local runs work; production MUST set the env var.
        import base64, hashlib
        return base64.urlsafe_b64encode(hashlib.sha256(self.secret_key.encode()).digest()).decode()

settings = Settings()

def effective_worker_id() -> str:
    if settings.worker_id: return settings.worker_id
    import socket
    return f"{socket.gethostname()}-{os.getpid()}"

def validate_for_production(s: Settings = settings):
    """Fail fast: a production process must NEVER run with dev fallbacks (Phase 9 audit C1/C2)."""
    if s.env != "production":
        return
    problems = []
    if s.fake_ffmpeg: problems.append("STREAMVAULT_FAKE_FFMPEG must be 0 in production")
    if not s.encryption_key: problems.append("STREAMVAULT_ENCRYPTION_KEY is required (generate a Fernet key)")
    else:
        try:
            from cryptography.fernet import Fernet
            Fernet(s.encryption_key.encode())
        except Exception: problems.append("STREAMVAULT_ENCRYPTION_KEY is not a valid Fernet key")
    if len(s.secret_key) < 32 or s.secret_key.startswith("dev-"): problems.append("STREAMVAULT_SECRET_KEY must be >=32 random chars")
    # altare-cloud exception (approved): SQLite is permitted there ONLY under /data,
    # enforced by validate_for_altare_cloud(); CORS '*' is permitted (Bearer auth, no cookies).
    if s.database_url.startswith("sqlite") and not s.is_altare_cloud(): problems.append("production requires PostgreSQL (STREAMVAULT_DATABASE_URL)")
    if "*" in s.cors_origins and not s.is_altare_cloud(): problems.append("STREAMVAULT_CORS_ORIGINS must not be '*' in production")
    if os.environ.get("STREAMVAULT_EMBEDDED_WORKER", "1") == "1" and s.env == "production":
        problems.append("embedded worker must be disabled on the API in production (STREAMVAULT_EMBEDDED_WORKER=0); worker_main owns publishing")
    if problems:
        raise RuntimeError("StreamVault production configuration invalid:\n- " + "\n- ".join(problems))
    if s.is_altare_cloud(): validate_for_altare_cloud(s)

def validate_for_altare_cloud(s: Settings = settings):
    """Fail fast for the altare-cloud profile (single-container Docker on an external
    host, persistent volume at /data). Secrets are mandatory; SQLite is permitted
    ONLY on the persistent volume; fake FFmpeg and embedded worker are forbidden
    (worker_main owns publishing as its own process in the container)."""
    if not s.is_altare_cloud():
        return
    problems = []
    if s.fake_ffmpeg: problems.append("STREAMVAULT_FAKE_FFMPEG must be 0 in the altare-cloud profile")
    if not s.encryption_key: problems.append("STREAMVAULT_ENCRYPTION_KEY is required (generate a Fernet key)")
    else:
        try:
            from cryptography.fernet import Fernet
            Fernet(s.encryption_key.encode())
        except Exception: problems.append("STREAMVAULT_ENCRYPTION_KEY is not a valid Fernet key")
    if len(s.secret_key) < 32 or s.secret_key.startswith("dev-"): problems.append("STREAMVAULT_SECRET_KEY must be >=32 random chars")
    if os.environ.get("STREAMVAULT_EMBEDDED_WORKER", "0") == "1": problems.append("STREAMVAULT_EMBEDDED_WORKER must be 0 in altare-cloud (worker_main owns publishing)")
    if s.database_url.startswith("sqlite"):
        path = s.database_url[len("sqlite:///"):] if s.database_url.startswith("sqlite:///") else s.database_url[len("sqlite://"):]
        if not (path.startswith("/data/") or path == "/data"):
            problems.append("altare-cloud SQLite must live on the persistent volume (STREAMVAULT_DATABASE_URL=sqlite:////data/streamvault.db)")
    if s.storage_backend == "local" and not (s.local_storage_dir == "/data" or s.local_storage_dir.startswith("/data/")):
        problems.append("altare-cloud local media storage must be under /data (STREAMVAULT_LOCAL_STORAGE_DIR=/data/media)")
    if problems:
        raise RuntimeError("StreamVault altare-cloud configuration invalid:\n- " + "\n- ".join(problems))

def validate_for_local(s: Settings = settings):
    """Fail fast for the local-pc profile (Phase 2). SQLite is REQUIRED here
    (no PostgreSQL/Redis/S3 needed); fake FFmpeg and bare binary names are
    forbidden — the eventual service must use validated absolute paths."""
    if not s.is_local_pc():
        return
    problems = []
    if s.fake_ffmpeg: problems.append("STREAMVAULT_FAKE_FFMPEG must be 0 in the local-pc profile")
    if not s.database_url.startswith("sqlite"): problems.append("local-pc profile requires SQLite (STREAMVAULT_DATABASE_URL=sqlite:///<data-root>/database/streamvault.db)")
    if s.storage_backend != "local": problems.append("local-pc profile requires STREAMVAULT_STORAGE_BACKEND=local (no S3)")
    if s.redis_url: problems.append("local-pc profile must not configure Redis (in-process broker only)")
    if os.path.exists(s.ffmpeg_bin) and not os.path.isabs(s.ffmpeg_bin):
        problems.append("STREAMVAULT_FFMPEG_BIN must be absolute in local-pc (installer-bundled path)")
    elif not os.path.isabs(s.ffmpeg_bin):
        problems.append("STREAMVAULT_FFMPEG_BIN must be an absolute path in local-pc (set by installer/service config; bare 'ffmpeg' relies on the user's PATH)")
    if not os.path.isabs(s.ffprobe_bin):
        problems.append("STREAMVAULT_FFPROBE_BIN must be an absolute path in local-pc")
    if problems:
        raise RuntimeError("StreamVault local-pc configuration invalid:\n- " + "\n- ".join(problems))

RES_RANK = {"480p": 480, "720p": 720, "1080p": 1080, "2160p": 2160, "4k": 2160}
PROFILES = {
    "480p":  {"width": 854, "height": 480, "video_kbps": 1500, "audio_kbps": 128, "fps": 30},
    "720p":  {"width": 1280, "height": 720, "video_kbps": 3500, "audio_kbps": 160, "fps": 30},
    "1080p": {"width": 1920, "height": 1080, "video_kbps": 6000, "audio_kbps": 192, "fps": 30},
    "1080p60": {"width": 1920, "height": 1080, "video_kbps": 9000, "audio_kbps": 192, "fps": 60},
}
