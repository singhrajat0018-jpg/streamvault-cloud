"""YouTube Data API v3 integration (Phase 9E).

Distinction enforced: RTMPS ingestion (ffmpeg publishing frames) is NOT the same
as a publicly LIVE broadcast. `yt_status` stores RTMPS_CONNECTING / RTMPS_CONNECTED /
INGESTING / YOUTUBE_TESTING / YOUTUBE_LIVE / YOUTUBE_ERROR and only reaches
YOUTUBE_LIVE from an API-confirmed lifecycleStatus == 'live'.
All HTTP goes through httpx with an injectable transport for tests."""
import httpx
from ..core.config import settings

TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
API = "https://www.googleapis.com/youtube/v3"
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]

def configured() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)

def build_auth_url(state: str = "streamvault") -> str:
    from urllib.parse import urlencode
    q = urlencode({"client_id": settings.google_client_id, "redirect_uri": settings.google_redirect_uri,
                   "response_type": "code", "scope": " ".join(SCOPES), "access_type": "offline",
                   "prompt": "consent", "state": state})
    return f"{AUTH_URL}?{q}"

def _client(transport=None):
    return httpx.Client(timeout=30, transport=transport)

def exchange_code(code: str, transport=None) -> dict:
    with _client(transport) as c:
        r = c.post(TOKEN_URL, data={"code": code, "client_id": settings.google_client_id,
                                    "client_secret": settings.google_client_secret,
                                    "redirect_uri": settings.google_redirect_uri, "grant_type": "authorization_code"})
        r.raise_for_status(); return r.json()

def refresh_access_token(refresh_token: str, transport=None) -> dict:
    with _client(transport) as c:
        r = c.post(TOKEN_URL, data={"refresh_token": refresh_token, "client_id": settings.google_client_id,
                                    "client_secret": settings.google_client_secret, "grant_type": "refresh_token"})
        r.raise_for_status(); return r.json()

def _api(access_token: str, method: str, path: str, transport=None, **kw):
    with _client(transport) as c:
        r = c.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {access_token}"}, **kw)
        r.raise_for_status()
        return r.json() if r.content else {}

def my_channel(access_token: str, transport=None) -> dict:
    return _api(access_token, "GET", "/channels", transport=transport, params={"part": "snippet", "mine": "true"})

def list_broadcasts(access_token: str, transport=None) -> dict:
    return _api(access_token, "GET", "/liveBroadcasts", transport=transport, params={"part": "snippet,status", "broadcastStatus": "all", "maxResults": 25})

def create_broadcast(access_token: str, title: str, privacy="unlisted", transport=None) -> dict:
    from datetime import datetime, timezone, timedelta
    start = (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {"snippet": {"title": title, "scheduledStartTime": start},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
            "contentDetails": {"monitorStream": {"enableMonitorStream": False}, "enableClosedCaptions": False}}
    return _api(access_token, "POST", "/liveBroadcasts", transport=transport, params={"part": "snippet,status,contentDetails"}, json=body)

def create_stream(access_token: str, title: str, transport=None) -> dict:
    body = {"snippet": {"title": title}, "cdn": {"format": "1080p", "ingestionType": "rtmp"}}
    return _api(access_token, "POST", "/liveStreams", transport=transport, params={"part": "snippet,cdn"}, json=body)

def bind_broadcast(access_token: str, broadcast_id: str, stream_id: str, transport=None) -> dict:
    return _api(access_token, "POST", "/liveBroadcasts/bind", transport=transport,
                params={"id": broadcast_id, "part": "id,snippet,status,contentDetails", "streamId": stream_id})

def get_broadcast(access_token: str, broadcast_id: str, transport=None) -> dict:
    return _api(access_token, "GET", "/liveBroadcasts", transport=transport,
                params={"part": "snippet,status,contentDetails", "id": broadcast_id})

def map_broadcast_status(broadcast: dict) -> str:
    """API lifecycleStatus → our yt_status. Only 'live' maps to YOUTUBE_LIVE."""
    life = ((broadcast or {}).get("status") or {}).get("lifeCycleStatus") or ""
    return {"live": "YOUTUBE_LIVE", "testing": "YOUTUBE_TESTING", "ready": "INGESTING",
            "liveSoon": "YOUTUBE_TESTING", "created": "RTMPS_CONNECTED",
            "complete": "STOPPED", "revoked": "YOUTUBE_ERROR"}.get(life, "YOUTUBE_ERROR" if life in ("allErrors",) else "INGESTING")

def ingestion_from_stream(stream_obj: dict):
    """Extract (ingest_address_without_key, stream_key) from a liveStreams resource. Key is a SECRET:
    callers must encrypt-store it immediately and never return/log it."""
    cdn = (stream_obj or {}).get("cdn") or {}
    info = cdn.get("ingestionInfo") or {}
    addr = info.get("ingestionAddress") or ""
    key = info.get("streamName") or ""
    return addr, key
