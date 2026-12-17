from typing import Optional, List
from pydantic import BaseModel, Field, field_validator

class RegisterIn(BaseModel):
    email: str
    password: str = Field(min_length=8)
    display_name: str = ""
    @field_validator("email")
    @classmethod
    def _email(cls, v):
        if "@" not in v or "." not in v.split("@")[-1]: raise ValueError("invalid email")
        return v.strip().lower()

class LoginIn(BaseModel):
    email: str; password: str

class DestinationIn(BaseModel):
    kind: str = "youtube"
    ingest_url: str
    stream_key: Optional[str] = None      # write-only, encrypted server-side, never echoed
    oauth_account: str = ""
    @field_validator("ingest_url")
    @classmethod
    def _url(cls, v):
        if not (v.startswith("rtmp://") or v.startswith("rtmps://")):
            raise ValueError("ingest_url must be rtmp:// or rtmps://")
        return v.rstrip("/")

class StreamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""; category: str = "general"; timezone: str = "UTC"
    profile: str = "1080p"
    custom_width: Optional[int] = None; custom_height: Optional[int] = None
    video_bitrate_kbps: Optional[int] = None; audio_bitrate_kbps: Optional[int] = None
    fps: int = 30; encoder: str = "libx264"
    source_mode: str = "playlist"  # playlist|single_video|live_input|local_bridge
    playlist_id: Optional[str] = None; media_id: Optional[str] = None; live_input_id: Optional[str] = None
    fallback_playlist_id: Optional[str] = None
    input_timeout_seconds: int = 30
    auto_recover: bool = True
    destination: Optional[DestinationIn] = None

class StreamPatch(BaseModel):
    name: Optional[str] = None; description: Optional[str] = None; category: Optional[str] = None
    timezone: Optional[str] = None; profile: Optional[str] = None
    video_bitrate_kbps: Optional[int] = None; audio_bitrate_kbps: Optional[int] = None
    fps: Optional[int] = None; encoder: Optional[str] = None
    source_mode: Optional[str] = None; playlist_id: Optional[str] = None; media_id: Optional[str] = None
    live_input_id: Optional[str] = None; fallback_playlist_id: Optional[str] = None
    input_timeout_seconds: Optional[int] = None; auto_recover: Optional[bool] = None
    destination: Optional[DestinationIn] = None

class MediaInitiate(BaseModel):
    filename: str; size_bytes: int = 0; mime_type: str = ""

class PlaylistCreate(BaseModel):
    name: str; loop: bool = True; shuffle: bool = False

class PlaylistPatch(BaseModel):
    name: Optional[str] = None; loop: Optional[bool] = None; shuffle: Optional[bool] = None
    repeat_item_id: Optional[str] = None

class PlaylistItemsIn(BaseModel):
    items: List[dict]  # [{media_id, repeat_count}] ordered

class ScheduleIn(BaseModel):
    stream_id: str; name: str = ""; action: str
    playlist_id: str = ""; recurrence: str = "once"
    run_at: Optional[str] = None; time_of_day: str = "09:00"; weekday: Optional[int] = None
    timezone: str = "UTC"; enabled: bool = True

class InputCreate(BaseModel):
    name: str; kind: str = "local_bridge"; ingest_url: str = ""

class HeartbeatIn(BaseModel):
    quality: str = ""; status: str = "connected"
