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
    max_concurrent_streams: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_CONCURRENT_STREAMS", 3))
    max_resolution: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_MAX_RESOLUTION", "1080p"))
    max_upload_mb: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_UPLOAD_MB", 2048))
    max_storage_gb: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_STORAGE_GB", 100))
    max_bitrate_kbps: int = field(default_factory=lambda: _int("STREAMVAULT_MAX_BITRATE_KBPS", 12000))
    log_retention_days: int = field(default_factory=lambda: _int("STREAMVAULT_LOG_RETENTION_DAYS", 30))
    worker_id: str = field(default_factory=lambda: os.environ.get("STREAMVAULT_WORKER_ID", "worker-local-1"))
    lease_seconds: int = field(default_factory=lambda: _int("STREAMVAULT_LEASE_SECONDS", 30))

    def fernet_key(self) -> str:
        if self.encryption_key:
            return self.encryption_key
        # DEV-ONLY deterministic fallback so local runs work; production MUST set the env var.
        import base64, hashlib
        return base64.urlsafe_b64encode(hashlib.sha256(self.secret_key.encode()).digest()).decode()

settings = Settings()

RES_RANK = {"480p": 480, "720p": 720, "1080p": 1080, "2160p": 2160, "4k": 2160}
PROFILES = {
    "480p":  {"width": 854, "height": 480, "video_kbps": 1500, "audio_kbps": 128, "fps": 30},
    "720p":  {"width": 1280, "height": 720, "video_kbps": 3500, "audio_kbps": 160, "fps": 30},
    "1080p": {"width": 1920, "height": 1080, "video_kbps": 6000, "audio_kbps": 192, "fps": 30},
    "1080p60": {"width": 1920, "height": 1080, "video_kbps": 9000, "audio_kbps": 192, "fps": 60},
}
