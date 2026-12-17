import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, Boolean, Float, DateTime, ForeignKey, Text, UniqueConstraint, Index
from sqlalchemy.orm import relationship
from ..core.database import Base

def uid(): return str(uuid.uuid4())
def now(): return datetime.now(timezone.utc)

class User(Base):
    __tablename__ = "users"
    id = Column(String, primary_key=True, default=uid)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    display_name = Column(String, default="")
    role = Column(String, default="user")  # user | admin
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=now)

class StreamDestination(Base):
    __tablename__ = "stream_destinations"
    id = Column(String, primary_key=True, default=uid)
    stream_id = Column(String, ForeignKey("streams.id"), nullable=False, index=True)
    kind = Column(String, default="youtube")  # youtube | generic_rtmp
    ingest_url = Column(String, nullable=False)  # base RTMPS URL without key
    oauth_account = Column(String, default="")   # optional connected account label
    created_at = Column(DateTime(timezone=True), default=now)

class StreamCredential(Base):
    __tablename__ = "stream_credentials"
    id = Column(String, primary_key=True, default=uid)
    stream_id = Column(String, ForeignKey("streams.id"), unique=True, nullable=False, index=True)
    stream_key_enc = Column(Text, nullable=False)        # Fernet-encrypted
    oauth_refresh_enc = Column(Text, default="")
    updated_at = Column(DateTime(timezone=True), default=now, onupdate=now)

class Stream(Base):
    __tablename__ = "streams"
    id = Column(String, primary_key=True, default=uid)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, default="")
    category = Column(String, default="general")
    timezone = Column(String, default="UTC")
    profile = Column(String, default="1080p")            # 480p|720p|1080p|1080p60|custom
    custom_width = Column(Integer, nullable=True)
    custom_height = Column(Integer, nullable=True)
    video_bitrate_kbps = Column(Integer, default=6000)
    audio_bitrate_kbps = Column(Integer, default=192)
    fps = Column(Integer, default=30)
    encoder = Column(String, default="libx264")
    source_mode = Column(String, default="playlist")     # playlist|single_video|live_input|local_bridge
    playlist_id = Column(String, ForeignKey("playlists.id"), nullable=True)
    media_id = Column(String, ForeignKey("media_files.id"), nullable=True)
    live_input_id = Column(String, ForeignKey("live_inputs.id"), nullable=True)
    fallback_playlist_id = Column(String, ForeignKey("playlists.id"), nullable=True)
    input_timeout_seconds = Column(Integer, default=30)
    auto_recover = Column(Boolean, default=True)
    state = Column(String, default="CREATED", index=True)
    desired_state = Column(String, default="STOPPED")    # RUNNING | STOPPED (reconciliation source of truth)
    current_source = Column(String, default="")          # playlist | live | fallback
    current_media_id = Column(String, default="")
    started_at = Column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    last_frame_at = Column(DateTime(timezone=True), nullable=True)
    last_successful_reconnect_at = Column(DateTime(timezone=True), nullable=True)
    error_count = Column(Integer, default=0)
    last_error = Column(Text, default="")
    yt_status = Column(String, default="")        # RTMPS_CONNECTING|RTMPS_CONNECTED|INGESTING|YOUTUBE_TESTING|YOUTUBE_LIVE|YOUTUBE_ERROR
    yt_broadcast_id = Column(String, default="")
    created_at = Column(DateTime(timezone=True), default=now)
    updated_at = Column(DateTime(timezone=True), default=now, onupdate=now)
    destination = relationship("StreamDestination", uselist=False, cascade="all, delete-orphan")
    credential = relationship("StreamCredential", uselist=False, cascade="all, delete-orphan")

class MediaFile(Base):
    __tablename__ = "media_files"
    id = Column(String, primary_key=True, default=uid)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    storage_key = Column(String, nullable=False, unique=True)
    original_filename = Column(String, default="")
    mime_type = Column(String, default="")
    size_bytes = Column(Integer, default=0)
    duration_seconds = Column(Float, nullable=True)
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)
    video_codec = Column(String, default="")
    audio_codec = Column(String, default="")
    status = Column(String, default="uploading")  # uploading|ready|invalid|failed
    probe_error = Column(Text, default="")
    thumbnail_key = Column(String, default="")
    created_at = Column(DateTime(timezone=True), default=now)

class Playlist(Base):
    __tablename__ = "playlists"
    id = Column(String, primary_key=True, default=uid)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    loop = Column(Boolean, default=True)
    shuffle = Column(Boolean, default=False)
    repeat_item_id = Column(String, default="")
    created_at = Column(DateTime(timezone=True), default=now)
    items = relationship("PlaylistItem", cascade="all, delete-orphan", order_by="PlaylistItem.position")

class PlaylistItem(Base):
    __tablename__ = "playlist_items"
    id = Column(String, primary_key=True, default=uid)
    playlist_id = Column(String, ForeignKey("playlists.id"), nullable=False, index=True)
    media_id = Column(String, ForeignKey("media_files.id"), nullable=False)
    position = Column(Integer, nullable=False)
    repeat_count = Column(Integer, default=1)

class StreamingWorker(Base):
    __tablename__ = "streaming_workers"
    id = Column(String, primary_key=True, default=uid)
    stream_id = Column(String, ForeignKey("streams.id"), nullable=False, index=True)
    worker_host = Column(String, default="")
    process_pid = Column(Integer, nullable=True)
    status = Column(String, default="STARTING")
    current_source = Column(String, default="")
    started_at = Column(DateTime(timezone=True), default=now)
    last_heartbeat_at = Column(DateTime(timezone=True), default=now)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    lease_epoch = Column(Integer, default=0)  # fencing token, incremented on every lease takeover
    restart_count = Column(Integer, default=0)
    frames = Column(Integer, default=0)
    dropped_frames = Column(Integer, default=0)
    bitrate_kbps = Column(Float, default=0)
    fps_actual = Column(Float, default=0)
    resolution = Column(String, default="")
    error_history = Column(Text, default="[]")  # JSON list, scrubbed
    __table_args__ = (Index("ix_one_active_worker", "stream_id", "status"),)

class StreamEvent(Base):
    __tablename__ = "stream_events"
    id = Column(String, primary_key=True, default=uid)
    stream_id = Column(String, ForeignKey("streams.id"), nullable=True, index=True)
    user_id = Column(String, default="")
    level = Column(String, default="info")   # info|warning|error|system|streaming
    kind = Column(String, default="event")
    message = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=now, index=True)

class StreamSchedule(Base):
    __tablename__ = "stream_schedules"
    id = Column(String, primary_key=True, default=uid)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    stream_id = Column(String, ForeignKey("streams.id"), nullable=False, index=True)
    name = Column(String, default="")
    action = Column(String, nullable=False)  # start|stop|activate_playlist
    playlist_id = Column(String, default="")
    recurrence = Column(String, default="once")  # once|daily|weekly
    run_at = Column(DateTime(timezone=True), nullable=True)
    time_of_day = Column(String, default="09:00")  # HH:MM in stream timezone (stored tz string; UTC offset applied by scheduler via zoneinfo when available)
    weekday = Column(Integer, nullable=True)  # 0=Mon..6=Sun for weekly
    timezone = Column(String, default="UTC")
    enabled = Column(Boolean, default=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=now)

class LiveInput(Base):
    __tablename__ = "live_inputs"
    id = Column(String, primary_key=True, default=uid)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    kind = Column(String, default="local_bridge")  # local_bridge|rtmp|rtmp_s
    ingest_url = Column(String, default="")        # cloud gateway URL the bridge/encoder pushes to
    bridge_token_hash = Column(String, default="") # sha256 of bridge token
    status = Column(String, default="disconnected") # connected|disconnected
    quality = Column(String, default="")
    last_heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=now)

class FallbackConfiguration(Base):
    __tablename__ = "fallback_configurations"
    id = Column(String, primary_key=True, default=uid)
    stream_id = Column(String, ForeignKey("streams.id"), unique=True, nullable=False)
    primary_source = Column(String, default="live_input")
    backup_source = Column(String, default="fallback_playlist")
    fallback_playlist_id = Column(String, default="")
    timeout_seconds = Column(Integer, default=30)
    auto_switch_back = Column(Boolean, default=True)
    updated_at = Column(DateTime(timezone=True), default=now, onupdate=now)

class UsageRecord(Base):
    __tablename__ = "usage_records"
    id = Column(String, primary_key=True, default=uid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    date = Column(String, nullable=False)  # YYYY-MM-DD
    streamed_seconds = Column(Float, default=0)
    egress_bytes = Column(Integer, default=0)
    storage_bytes = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=now)

class SystemSetting(Base):
    __tablename__ = "system_settings"
    key = Column(String, primary_key=True)
    value = Column(Text, default="")

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(String, primary_key=True, default=uid)
    user_id = Column(String, default="")
    action = Column(String, nullable=False)
    target = Column(String, default="")
    detail = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=now, index=True)

__all_models__ = [User, Stream, StreamDestination, StreamCredential, MediaFile, Playlist, PlaylistItem,
                  StreamingWorker, StreamEvent, StreamSchedule, LiveInput, FallbackConfiguration,
                  UsageRecord, SystemSetting, AuditLog]
