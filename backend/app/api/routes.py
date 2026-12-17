import io, os, time, uuid, hashlib, asyncio, threading, tempfile
from collections import defaultdict
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.config import settings, PROFILES, RES_RANK
from ..core.security import hash_password, verify_password, create_access_token, decode_token, encrypt_secret, decrypt_secret, scrub
from ..core.broker import broker
from ..core.cloud import get_provider
from ..models import (User, Stream, StreamDestination, StreamCredential, MediaFile, Playlist, PlaylistItem,
                      StreamingWorker, StreamEvent, StreamSchedule, LiveInput, FallbackConfiguration,
                      UsageRecord, AuditLog, CloudServer, ScaleRequest, BenchmarkResult)
from ..schemas import (RegisterIn, LoginIn, StreamCreate, StreamPatch, DestinationIn, MediaInitiate,
                       PlaylistCreate, PlaylistPatch, PlaylistItemsIn, ScheduleIn, InputCreate, HeartbeatIn)
from ..services.storage import storage
from ..services.probe import probe_media, ffmpeg_available, ffmpeg_version
from ..services.events import record_event, audit
from ..services.supervisor import supervisor, CapacityQueued
from ..services import capacity as cap
from ..services.scheduler import compute_next
from ..streaming.state_machine import assert_transition, InvalidTransition
from .deps import get_current_user, sha256_hex

router = APIRouter()
_rate = defaultdict(list)
def _now(): return datetime.now(timezone.utc)
def _aware(dt): return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

def rate_ok(key, limit=10, window=60):
    now = time.time(); q = [t for t in _rate[key] if now - t < window]; _rate[key] = q
    if len(q) >= limit: return False
    q.append(now); return True

# ---------------- helpers ----------------
def own_stream(db, sid, user):
    s = db.get(Stream, sid)
    if not s or (user.role != "admin" and s.owner_id != user.id): raise HTTPException(404, "stream not found")
    return s

def stream_dto(db, s: Stream):
    dest = db.query(StreamDestination).filter(StreamDestination.stream_id == s.id).first()
    wk = (db.query(StreamingWorker).filter(StreamingWorker.stream_id == s.id)
          .order_by(StreamingWorker.started_at.desc()).first())
    uptime = int((_now() - _aware(s.started_at)).total_seconds()) if s.started_at and s.state in ("LIVE", "FALLBACK") else 0
    return {"id": s.id, "name": s.name, "description": s.description, "category": s.category, "timezone": s.timezone,
            "profile": s.profile, "video_bitrate_kbps": s.video_bitrate_kbps, "audio_bitrate_kbps": s.audio_bitrate_kbps,
            "fps": s.fps, "encoder": s.encoder, "source_mode": s.source_mode, "playlist_id": s.playlist_id,
            "media_id": s.media_id, "live_input_id": s.live_input_id, "fallback_playlist_id": s.fallback_playlist_id,
            "input_timeout_seconds": s.input_timeout_seconds, "auto_recover": s.auto_recover,
            "state": s.state, "desired_state": s.desired_state, "current_source": s.current_source,
            "current_media_id": s.current_media_id, "started_at": str(s.started_at) if s.started_at else None,
            "uptime_seconds": uptime, "last_heartbeat_at": str(s.last_heartbeat_at) if s.last_heartbeat_at else None,
            "last_frame_at": str(s.last_frame_at) if s.last_frame_at else None,
            "last_successful_reconnect_at": str(s.last_successful_reconnect_at) if s.last_successful_reconnect_at else None,
            "error_count": s.error_count, "last_error": s.last_error,
            "yt_status": getattr(s, "yt_status", "") or "", "yt_broadcast_id": getattr(s, "yt_broadcast_id", "") or "",
            "assigned_server_id": getattr(s, "assigned_server_id", None), "queued_at": str(s.queued_at) if getattr(s, "queued_at", None) else None,
            "placement_reason": getattr(s, "placement_reason", "") or "",
            "reserved": {"cpu_cores": getattr(s, "reserved_cpu_cores", 0) or 0, "ram_gb": getattr(s, "reserved_ram_gb", 0) or 0,
                         "egress_kbps": getattr(s, "reserved_egress_kbps", 0) or 0},
            "estimate": cap.estimate_for_stream(s),
            "destination": {"kind": dest.kind, "ingest_url": dest.ingest_url, "oauth_account": dest.oauth_account} if dest else None,
            "has_stream_key": bool(dest), "worker": ({"status": wk.status, "pid": wk.process_pid, "frames": wk.frames,
                "dropped_frames": wk.dropped_frames, "bitrate_kbps": wk.bitrate_kbps, "fps_actual": wk.fps_actual,
                "resolution": wk.resolution, "restart_count": wk.restart_count, "worker_host": wk.worker_host,
                "lease_epoch": getattr(wk, "lease_epoch", 0) or 0} if wk else None),
            "created_at": str(s.created_at)}

def apply_profile_defaults(body: StreamCreate):
    prof = PROFILES.get(body.profile or "1080p")
    if prof:
        if body.video_bitrate_kbps is None: body.video_bitrate_kbps = prof["video_kbps"]
        if body.audio_bitrate_kbps is None: body.audio_bitrate_kbps = prof["audio_kbps"]
        if not body.fps: body.fps = prof["fps"]

def validate_limits(body, is_patch=False):
    res = getattr(body, "profile", None)
    if res and res in RES_RANK and settings.max_resolution in RES_RANK:
        if RES_RANK[res] > RES_RANK[settings.max_resolution]:
            raise HTTPException(400, f"profile {res} exceeds plan maximum {settings.max_resolution}")
    vb = getattr(body, "video_bitrate_kbps", None)
    if vb and vb > settings.max_bitrate_kbps:
        raise HTTPException(400, f"video bitrate {vb} exceeds plan maximum {settings.max_bitrate_kbps} kbps")

def validate_playable(db, user, body):
    mode = getattr(body, "source_mode", None)
    if mode == "playlist" and getattr(body, "playlist_id", None):
        items = db.query(PlaylistItem).filter(PlaylistItem.playlist_id == body.playlist_id).all()
        if not items: raise HTTPException(400, "playlist is empty")
        for it in items:
            m = db.get(MediaFile, it.media_id)
            if not m or m.status != "ready": raise HTTPException(400, f"playlist media {it.media_id} is not ready/valid")
    if mode == "single_video" and getattr(body, "media_id", None):
        m = db.get(MediaFile, body.media_id)
        if not m or m.status != "ready": raise HTTPException(400, "selected media is not ready/valid")

def upsert_destination(db, stream, dest_in: DestinationIn):
    dest = db.query(StreamDestination).filter(StreamDestination.stream_id == stream.id).first()
    if not dest:
        dest = StreamDestination(stream_id=stream.id, kind=dest_in.kind, ingest_url=dest_in.ingest_url, oauth_account=dest_in.oauth_account)
        db.add(dest)
    else:
        dest.kind, dest.ingest_url, dest.oauth_account = dest_in.kind, dest_in.ingest_url, dest_in.oauth_account
    if dest_in.stream_key:
        cred = db.query(StreamCredential).filter(StreamCredential.stream_id == stream.id).first()
        enc = encrypt_secret(dest_in.stream_key)
        if cred: cred.stream_key_enc = enc
        else: db.add(StreamCredential(stream_id=stream.id, stream_key_enc=enc))
    db.commit()

# ---------------- health ----------------
@router.get("/health")
def health(): return {"status": "ok", "service": "streamvault-api", "env": settings.env}

@router.get("/service/status")
def service_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Phase 3: Windows-service status for the dashboard. In dev/embedded mode
    reports the API process itself; under the service it reports the SCM core."""
    from ..core.service_status import get_status
    st = get_status()
    return {**st, "workers_alive": sum(1 for w in supervisor.workers.values() if w.alive),
            "workers_total": len(supervisor.workers),
            "active_streams": len(cap.active_streams(db)),
            "profile": settings.resolved_profile()}

@router.get("/health/ffmpeg")
def health_ffmpeg(): return {"available": ffmpeg_available(), "version": ffmpeg_version(), "fake": settings.fake_ffmpeg}

# ---------------- auth ----------------
@router.post("/auth/register", status_code=201)
def register(body: RegisterIn, req: Request, db: Session = Depends(get_db)):
    if not rate_ok(f"reg:{req.client.host if req.client else 'x'}", 10): raise HTTPException(429, "too many attempts")
    if db.query(User).filter(User.email == body.email).first(): raise HTTPException(409, "email already registered")
    u = User(email=body.email, password_hash=hash_password(body.password), display_name=body.display_name)
    db.add(u); db.commit(); db.refresh(u)
    audit(db, u.id, "auth.register", u.id, body.email)
    return {"id": u.id, "email": u.email, "display_name": u.display_name, "access_token": create_access_token(u.id, u.role), "token_type": "bearer"}

@router.post("/auth/login")
def login(body: LoginIn, req: Request, db: Session = Depends(get_db)):
    if not rate_ok(f"login:{req.client.host if req.client else 'x'}", 15): raise HTTPException(429, "too many attempts")
    u = db.query(User).filter(User.email == body.email.lower().strip()).first()
    if not u or not verify_password(body.password, u.password_hash): raise HTTPException(401, "invalid credentials")
    audit(db, u.id, "auth.login", u.id, body.email)
    return {"id": u.id, "email": u.email, "display_name": u.display_name, "role": u.role,
            "access_token": create_access_token(u.id, u.role), "token_type": "bearer"}

@router.post("/auth/logout")
def logout(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    audit(db, user.id, "auth.logout", user.id, user.email); return {"ok": True}

@router.get("/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email, "display_name": user.display_name, "role": user.role, "created_at": str(user.created_at)}

# YouTube OAuth (real exchange only when Google client configured; otherwise explicit 501 — no fake connect)
@router.get("/integrations/youtube/status")
def yt_status(user: User = Depends(get_current_user)):
    from ..integrations import youtube as yt
    configured = yt.configured()
    return {"configured": configured, "mode": "oauth" if configured else "manual_rtmps",
            "auth_url": yt.build_auth_url() if configured else None,
            "note": "Manual RTMPS always works. OAuth broadcast lifecycle needs Google client config." if not configured else "OAuth client configured — use auth_url, then POST the returned code to /integrations/youtube/connect."}

@router.post("/integrations/youtube/connect")
def yt_connect(body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Exchange an OAuth code, store the refresh token ENCRYPTED on the target stream's credential row."""
    from ..integrations import youtube as yt
    if not yt.configured():
        raise HTTPException(501, "YouTube OAuth not configured on server (GOOGLE_CLIENT_ID/SECRET). Use manual RTMPS stream key.")
    code, sid = body.get("code", ""), body.get("stream_id", "")
    if not code or not sid: raise HTTPException(400, "code and stream_id are required")
    stream = own_stream(db, sid, user)
    try:
        tok = yt.exchange_code(code)
    except Exception as e:
        raise HTTPException(502, f"token exchange failed: {str(e)[:300]}")
    refresh = tok.get("refresh_token")
    if not refresh: raise HTTPException(502, "Google did not return a refresh token (revoke prior consent and retry with prompt=consent)")
    cred = db.query(StreamCredential).filter(StreamCredential.stream_id == stream.id).first()
    if not cred:
        cred = StreamCredential(stream_id=stream.id, stream_key_enc=encrypt_secret(""))
        db.add(cred)
    cred.oauth_refresh_enc = encrypt_secret(refresh); db.commit()
    audit(db, user.id, "youtube.connect", stream.id, "oauth refresh token stored (encrypted)")
    return {"ok": True, "connected_stream_id": stream.id, "has_refresh_token": True}

def _yt_access(db, stream):
    from ..integrations import youtube as yt
    cred = db.query(StreamCredential).filter(StreamCredential.stream_id == stream.id).first()
    if not cred or not cred.oauth_refresh_enc: raise HTTPException(400, "YouTube OAuth not connected for this stream (POST /integrations/youtube/connect first)")
    try:
        tok = yt.refresh_access_token(decrypt_secret(cred.oauth_refresh_enc))
    except Exception as e:
        stream.yt_status = "YOUTUBE_ERROR"; db.commit()
        raise HTTPException(502, f"refresh token exchange failed: {str(e)[:300]}")
    if tok.get("refresh_token"):
        cred.oauth_refresh_enc = encrypt_secret(tok["refresh_token"]); db.commit()
    return tok["access_token"]

@router.post("/streams/{sid}/youtube/broadcast")
def yt_create_broadcast(sid: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Create broadcast + RTMP stream via API, bind them, store the stream key ENCRYPTED (never returned)."""
    from ..integrations import youtube as yt
    stream = own_stream(db, sid, user)
    access = _yt_access(db, stream)
    title = body.get("title") or stream.name
    privacy = body.get("privacy_status") or "unlisted"
    try:
        bc = yt.create_broadcast(access, title, privacy)
        ls = yt.create_stream(access, title)
        yt.bind_broadcast(access, bc["id"], ls["id"])
        ingest_addr, skey = yt.ingestion_from_stream(ls)
    except Exception as e:
        raise HTTPException(502, f"YouTube API error during broadcast setup: {str(e)[:400]}")
    stream.yt_broadcast_id = bc["id"]
    stream.yt_status = yt.map_broadcast_status(bc)
    db.commit()
    if ingest_addr:
        upsert_destination(db, stream, DestinationIn(kind="youtube", ingest_url=ingest_addr,
                                                     stream_key=skey if skey else None, oauth_account="youtube-api"))
    audit(db, user.id, "youtube.broadcast.create", stream.id, bc["id"])
    record_event(db, stream_id=stream.id, user_id=user.id, level="info", kind="youtube_broadcast_created",
                 message=f"YouTube broadcast {bc['id']} created+bound via API; yt_status={stream.yt_status} (RTMPS ingest is separate — start the worker to publish)")
    return {"ok": True, "broadcast_id": bc["id"], "yt_status": stream.yt_status,
            "note": "Stream key/ingest stored encrypted server-side and not returned. Start the stream to begin RTMPS ingestion."}

@router.get("/streams/{sid}/youtube/status")
def yt_broadcast_status(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from ..integrations import youtube as yt
    stream = own_stream(db, sid, user)
    if not stream.yt_broadcast_id:
        return {"yt_status": stream.yt_status or "NOT_CREATED", "broadcast_id": "",
                "note": "No API broadcast bound. If ffmpeg is publishing, ingestion may be active but public LIVE is API-unverified."}
    access = _yt_access(db, stream)
    try:
        data = yt.get_broadcast(access, stream.yt_broadcast_id)
    except Exception as e:
        raise HTTPException(502, f"YouTube API error: {str(e)[:300]}")
    items = data.get("items") or []
    bc = items[0] if items else {}
    stream.yt_status = yt.map_broadcast_status(bc); db.commit()
    return {"yt_status": stream.yt_status, "broadcast_id": stream.yt_broadcast_id,
            "lifecycleStatus": ((bc.get("status") or {}).get("lifeCycleStatus") or ""),
            "privacyStatus": ((bc.get("status") or {}).get("privacyStatus") or "")}

# ---------------- streams ----------------
@router.post("/streams", status_code=201)
def create_stream(body: StreamCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    apply_profile_defaults(body); validate_limits(body)
    if body.playlist_id:
        p = db.get(Playlist, body.playlist_id)
        if not p or p.owner_id != user.id: raise HTTPException(400, "playlist not found")
    validate_playable(db, user, body)
    s = Stream(owner_id=user.id, name=body.name, description=body.description, category=body.category, timezone=body.timezone,
               profile=body.profile, custom_width=body.custom_width, custom_height=body.custom_height,
               video_bitrate_kbps=body.video_bitrate_kbps, audio_bitrate_kbps=body.audio_bitrate_kbps, fps=body.fps,
               encoder=body.encoder, source_mode=body.source_mode, playlist_id=body.playlist_id, media_id=body.media_id,
               live_input_id=body.live_input_id, fallback_playlist_id=body.fallback_playlist_id,
               input_timeout_seconds=body.input_timeout_seconds, auto_recover=body.auto_recover, state="CREATED")
    db.add(s); db.commit(); db.refresh(s)
    if body.destination: upsert_destination(db, s, body.destination)
    if body.fallback_playlist_id:
        fb = db.query(FallbackConfiguration).filter(FallbackConfiguration.stream_id == s.id).first()
        if not fb: db.add(FallbackConfiguration(stream_id=s.id, fallback_playlist_id=body.fallback_playlist_id, timeout_seconds=body.input_timeout_seconds)); db.commit()
    audit(db, user.id, "stream.create", s.id, s.name)
    record_event(db, stream_id=s.id, user_id=user.id, level="info", kind="stream_created", message=f"stream '{s.name}' created")
    return stream_dto(db, s)

@router.get("/streams")
def list_streams(q: str = "", state: str = "", limit: int = 100, offset: int = 0, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(Stream).filter(Stream.owner_id == user.id) if user.role != "admin" else db.query(Stream)
    if q: query = query.filter(Stream.name.ilike(f"%{q}%"))
    if state: query = query.filter(Stream.state == state)
    rows = query.order_by(Stream.created_at.desc()).offset(offset).limit(limit).all()
    return {"total": query.count(), "items": [stream_dto(db, s) for s in rows]}

@router.get("/streams/{sid}")
def get_stream(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return stream_dto(db, own_stream(db, sid, user))

@router.patch("/streams/{sid}")
def patch_stream(sid: str, body: StreamPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = own_stream(db, sid, user); validate_limits(body); validate_playable(db, user, body)
    for f in ["name","description","category","timezone","profile","video_bitrate_kbps","audio_bitrate_kbps","fps","encoder",
              "source_mode","playlist_id","media_id","live_input_id","fallback_playlist_id","input_timeout_seconds","auto_recover"]:
        v = getattr(body, f)
        if v is not None: setattr(s, f, v)
    db.commit()
    if body.destination: upsert_destination(db, s, body.destination)
    audit(db, user.id, "stream.update", s.id, s.name)
    # hot-swap: if live, restart worker to pick up new source/config without dropping desired state
    if s.desired_state == "RUNNING":
        try: supervisor.restart_stream(db, s)
        except Exception as e: record_event(db, stream_id=s.id, level="warning", kind="hot_swap_failed", message=str(e)[:400])
    return stream_dto(db, s)

@router.delete("/streams/{sid}")
def delete_stream(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = own_stream(db, sid, user)
    if s.desired_state == "RUNNING":
        s.desired_state = "STOPPED"; db.commit(); supervisor.stop_stream(db, s)
    # FK enforcement (Phase 2 SQLite hardening) exposes orphan-prone children:
    # remove dependent rows explicitly before the stream. Media/playlists are
    # NOT deleted (shared library rows; only this stream's own records go).
    from ..models import FallbackConfiguration as _FB
    for _m in (StreamingWorker, StreamEvent, StreamSchedule, _FB, StreamDestination, StreamCredential):
        db.query(_m).filter(_m.stream_id == s.id).delete(synchronize_session=False)
    audit(db, user.id, "stream.delete", s.id, s.name); db.delete(s); db.commit(); return {"ok": True}

@router.post("/streams/{sid}/start")
def start_stream(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = own_stream(db, sid, user)
    if s.desired_state == "RUNNING" and s.id in supervisor.workers and supervisor.workers[s.id].alive:
        return {"ok": True, "idempotent": True, "state": s.state}  # idempotent start
    try: assert_transition(s.state, "VALIDATING")
    except InvalidTransition: pass  # restart from FAILED/STOPPED allowed by machine; supervisor authoritative
    s.state = "VALIDATING"; db.commit()
    validate_playable(db, user, s)
    # Phase 9: the global limit is enforced by placement. Over-limit / no-capacity
    # streams are QUEUED (desired RUNNING, FIFO promotion on later ticks), never
    # rejected and never allowed to exceed the configured maximum.
    s.desired_state = "RUNNING"; s.state = "QUEUED"
    if not s.queued_at: s.queued_at = _now()
    db.commit()
    prod_control_plane = settings.env == "production" and os.environ.get("STREAMVAULT_EMBEDDED_WORKER", "1") == "0"
    try:
        if prod_control_plane:
            supervisor.place_only(db, s)  # always raises CapacityQueued with the outcome
        res = supervisor.start_stream(db, s)
    except CapacityQueued as e:
        audit(db, user.id, "stream.start_queued", s.id, s.name)
        db.refresh(s)
        return {"ok": True, "queued": True, "placed": bool(s.assigned_server_id), "state": s.state,
                "assigned_server_id": s.assigned_server_id, "reason": e.reason,
                "limit": cap.effective_limit(db)}
    except ValueError as e:
        s.desired_state = "STOPPED"; s.state = "FAILED"; s.last_error = str(e); db.commit()
        raise HTTPException(400, str(e))
    audit(db, user.id, "stream.start", s.id, s.name)
    db.refresh(s)
    return {"ok": True, "queued": False, "state": s.state, **res}

@router.post("/streams/{sid}/stop")
def stop_stream(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = own_stream(db, sid, user)
    s.desired_state = "STOPPED"; db.commit()
    supervisor.stop_stream(db, s)  # idempotent
    audit(db, user.id, "stream.stop", s.id, s.name); db.refresh(s)
    return {"ok": True, "state": s.state}

@router.post("/streams/{sid}/restart")
def restart_stream(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = own_stream(db, sid, user)
    if s.desired_state != "RUNNING": raise HTTPException(400, "stream is not running")
    src = s.current_source
    supervisor.restart_stream(db, s)
    audit(db, user.id, "stream.restart", s.id, s.name); db.refresh(s)
    return {"ok": True, "state": s.state}

@router.get("/streams/{sid}/events")
def stream_events(sid: str, limit: int = 100, level: str = "", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    own_stream(db, sid, user)
    q = db.query(StreamEvent).filter(StreamEvent.stream_id == sid)
    if level: q = q.filter(StreamEvent.level == level)
    rows = q.order_by(StreamEvent.created_at.desc()).limit(limit).all()
    return {"items": [{"id": e.id, "level": e.level, "kind": e.kind, "message": e.message, "created_at": str(e.created_at)} for e in rows]}

# ---------------- media ----------------
ALLOWED_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
def _finalize_media(db, m: MediaFile):
    try:
        path = storage.local_path(m.storage_key) if settings.storage_backend == "local" else storage.materialize(m.storage_key, tempfile.gettempdir())
        pr = probe_media(path)
        m.duration_seconds, m.width, m.height = pr.get("duration"), pr.get("width"), pr.get("height")
        m.video_codec, m.audio_codec = pr.get("video_codec", ""), pr.get("audio_codec", "")
        m.probe_error = pr.get("probe_error", "")
        m.status = "ready"
    except Exception as e:
        m.status = "invalid"; m.probe_error = str(e)[:500]
    db.commit()

def media_dto(m):
    return {"id": m.id, "name": m.name, "original_filename": m.original_filename, "mime_type": m.mime_type,
            "size_bytes": m.size_bytes, "duration_seconds": m.duration_seconds, "width": m.width, "height": m.height,
            "video_codec": m.video_codec, "audio_codec": m.audio_codec, "status": m.status, "probe_error": m.probe_error,
            "storage_key": m.storage_key, "created_at": str(m.created_at)}

@router.post("/media/upload/initiate", status_code=201)
def media_initiate(body: MediaInitiate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ext = os.path.splitext(body.filename)[1].lower()
    if ext not in ALLOWED_EXT: raise HTTPException(400, f"unsupported extension {ext}")
    if body.size_bytes > settings.max_upload_mb * 1024 * 1024: raise HTTPException(400, "file exceeds plan upload limit")
    _check_storage(db, user, body.size_bytes)
    mid = str(uuid.uuid4()); key = f"{user.id}/{mid}{ext}"
    m = MediaFile(id=mid, owner_id=user.id, name=body.filename, storage_key=key, original_filename=body.filename,
                  mime_type=body.mime_type, size_bytes=body.size_bytes, status="uploading")
    db.add(m); db.commit()
    return {"media_id": mid, "upload_path": f"/media/upload/{mid}/content", "complete_path": f"/media/upload/{mid}/complete"}

def _check_storage(db, user, incoming=0):
    total = sum(m.size_bytes or 0 for m in db.query(MediaFile).filter(MediaFile.owner_id == user.id, MediaFile.status == "ready").all())
    if total + incoming > settings.max_storage_gb * 1024 ** 3:
        raise HTTPException(403, "storage plan limit exceeded")

def _spool_to_tmpfile(chunks, max_bytes):
    """Stream an upload to a temp file (never whole-file RAM — audit H5). Returns (path, size)."""
    import tempfile as _tf
    fd, path = _tf.mkstemp(prefix="sv-upload-")
    size = 0
    with os.fdopen(fd, "wb") as f:
        for chunk in chunks:
            if not chunk: continue
            size += len(chunk)
            if size > max_bytes:
                f.close(); os.remove(path); raise HTTPException(400, "file exceeds plan upload limit")
            f.write(chunk)
    if size == 0: os.remove(path); raise HTTPException(400, "empty upload")
    return path, size

@router.put("/media/upload/{mid}/content")
async def media_content(mid: str, req: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(MediaFile, mid)
    if not m or m.owner_id != user.id: raise HTTPException(404, "media not found")
    import tempfile as _tf
    fd, path = _tf.mkstemp(prefix="sv-upload-"); size = 0; max_b = settings.max_upload_mb * 1024 * 1024
    try:
        with os.fdopen(fd, "wb") as f:
            async for chunk in req.stream():
                if not chunk: continue
                size += len(chunk)
                if size > max_b: raise HTTPException(400, "file exceeds plan upload limit")
                f.write(chunk)
        if size == 0: raise HTTPException(400, "empty upload")
        storage.put_file(m.storage_key, path); m.size_bytes = size; db.commit()
        return {"ok": True, "size_bytes": size}
    finally:
        if os.path.exists(path): os.remove(path)

@router.post("/media/upload/{mid}/complete")
def media_complete(mid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(MediaFile, mid)
    if not m or m.owner_id != user.id: raise HTTPException(404, "media not found")
    if not storage.exists(m.storage_key): raise HTTPException(400, "uploaded content missing")
    _finalize_media(db, m)
    return media_dto(m)

@router.post("/media/upload", status_code=201)
async def media_upload_direct(file: UploadFile = File(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXT: raise HTTPException(400, f"unsupported extension {ext}")
    def _chunks():
        while True:
            c = file.file.read(1024 * 1024)
            if not c: break
            yield c
    tmp_path, size = _spool_to_tmpfile(_chunks(), settings.max_upload_mb * 1024 * 1024)
    try:
        _check_storage(db, user, size)
        mid = str(uuid.uuid4()); key = f"{user.id}/{mid}{ext}"
        storage.put_file(key, tmp_path)
    finally:
        if os.path.exists(tmp_path): os.remove(tmp_path)
    m = MediaFile(id=mid, owner_id=user.id, name=file.filename, storage_key=key, original_filename=file.filename,
                  mime_type=file.content_type or "", size_bytes=size, status="uploading")
    db.add(m); db.commit(); _finalize_media(db, m)
    return media_dto(m)

@router.get("/media")
def list_media(q: str = "", status: str = "", limit: int = 100, offset: int = 0, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(MediaFile).filter(MediaFile.owner_id == user.id)
    if q: query = query.filter(MediaFile.name.ilike(f"%{q}%"))
    if status: query = query.filter(MediaFile.status == status)
    total = query.count()
    rows = query.order_by(MediaFile.created_at.desc()).offset(offset).limit(limit).all()
    used = sum(m.size_bytes or 0 for m in db.query(MediaFile).filter(MediaFile.owner_id == user.id).all())
    return {"total": total, "storage_used_bytes": used, "storage_limit_bytes": settings.max_storage_gb * 1024 ** 3,
            "items": [media_dto(m) for m in rows]}

@router.get("/media/{mid}")
def get_media(mid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(MediaFile, mid)
    if not m or m.owner_id != user.id: raise HTTPException(404, "media not found")
    return media_dto(m)

@router.delete("/media/{mid}")
def delete_media(mid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(MediaFile, mid)
    if not m or m.owner_id != user.id: raise HTTPException(404, "media not found")
    # block deletion while referenced by a running stream's playlist
    running_ids = {s.playlist_id for s in db.query(Stream).filter(Stream.desired_state == "RUNNING").all()}
    refs = db.query(PlaylistItem).filter(PlaylistItem.media_id == mid).all()
    if any(r.playlist_id in running_ids for r in refs):
        raise HTTPException(409, "media is in a playlist used by a running stream")
    storage.delete(m.storage_key); db.delete(m); db.commit(); return {"ok": True}

@router.post("/media/{mid}/replace")
async def replace_media(mid: str, file: UploadFile = File(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(MediaFile, mid)
    if not m or m.owner_id != user.id: raise HTTPException(404, "media not found")
    def _chunks2():
        while True:
            c = file.file.read(1024 * 1024)
            if not c: break
            yield c
    tmp_path, size = _spool_to_tmpfile(_chunks2(), settings.max_upload_mb * 1024 * 1024)
    try: storage.put_file(m.storage_key, tmp_path)
    finally:
        if os.path.exists(tmp_path): os.remove(tmp_path)
    m.size_bytes = size; m.status = "uploading"; db.commit()
    _finalize_media(db, m)
    record_event(db, stream_id="", user_id=user.id, level="info", kind="media_replaced", message=f"media {m.name} replaced")
    return media_dto(m)

# ---------------- playlists ----------------
def playlist_dto(db, p):
    items = []
    for it in p.items:
        m = db.get(MediaFile, it.media_id)
        items.append({"id": it.id, "media_id": it.media_id, "position": it.position, "repeat_count": it.repeat_count,
                      "name": m.name if m else "", "duration_seconds": m.duration_seconds if m else None, "status": m.status if m else "missing"})
    total_dur = sum((i["duration_seconds"] or 0) * i["repeat_count"] for i in items)
    return {"id": p.id, "name": p.name, "loop": p.loop, "shuffle": p.shuffle, "repeat_item_id": p.repeat_item_id,
            "total_duration_seconds": total_dur, "items": items, "created_at": str(p.created_at)}

@router.post("/playlists", status_code=201)
def create_playlist(body: PlaylistCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = Playlist(owner_id=user.id, name=body.name, loop=body.loop, shuffle=body.shuffle)
    db.add(p); db.commit(); db.refresh(p); return playlist_dto(db, p)

@router.get("/playlists")
def list_playlists(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(Playlist).filter(Playlist.owner_id == user.id).order_by(Playlist.created_at.desc()).all()
    return {"items": [playlist_dto(db, p) for p in rows]}

@router.patch("/playlists/{pid}")
def patch_playlist(pid: str, body: PlaylistPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Playlist, pid)
    if not p or p.owner_id != user.id: raise HTTPException(404, "playlist not found")
    for f in ["name", "loop", "shuffle", "repeat_item_id"]:
        v = getattr(body, f)
        if v is not None: setattr(p, f, v)
    db.commit(); return playlist_dto(db, p)

@router.delete("/playlists/{pid}")
def delete_playlist(pid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Playlist, pid)
    if not p or p.owner_id != user.id: raise HTTPException(404, "playlist not found")
    db.delete(p); db.commit(); return {"ok": True}

@router.put("/playlists/{pid}/items")
def set_playlist_items(pid: str, body: PlaylistItemsIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Playlist, pid)
    if not p or p.owner_id != user.id: raise HTTPException(404, "playlist not found")
    # validate all before mutating
    for it in body.items:
        m = db.get(MediaFile, it.get("media_id", ""))
        if not m or m.owner_id != user.id: raise HTTPException(400, f"media {it.get('media_id')} not found")
        if m.status != "ready": raise HTTPException(400, f"media {m.name} is not ready")
    db.query(PlaylistItem).filter(PlaylistItem.playlist_id == pid).delete()
    for idx, it in enumerate(body.items):
        db.add(PlaylistItem(playlist_id=pid, media_id=it["media_id"], position=idx, repeat_count=max(1, int(it.get("repeat_count") or 1))))
    db.commit(); db.refresh(p)
    # hot-reload running streams using this playlist
    for s in db.query(Stream).filter(Stream.playlist_id == pid, Stream.desired_state == "RUNNING").all():
        supervisor.restart_stream(db, s)
    return playlist_dto(db, p)

# ---------------- schedules ----------------
def schedule_dto(s):
    return {"id": s.id, "stream_id": s.stream_id, "name": s.name, "action": s.action, "playlist_id": s.playlist_id,
            "recurrence": s.recurrence, "run_at": str(s.run_at) if s.run_at else None, "time_of_day": s.time_of_day,
            "weekday": s.weekday, "timezone": s.timezone, "enabled": s.enabled,
            "last_run_at": str(s.last_run_at) if s.last_run_at else None, "next_run_at": str(s.next_run_at) if s.next_run_at else None}

@router.post("/schedules", status_code=201)
def create_schedule(body: ScheduleIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    own_stream(db, body.stream_id, user)
    run_at = None
    if body.run_at:
        try: run_at = datetime.fromisoformat(body.run_at.replace("Z", "+00:00"))
        except Exception: raise HTTPException(400, "invalid run_at ISO8601")
    s = StreamSchedule(owner_id=user.id, stream_id=body.stream_id, name=body.name, action=body.action, playlist_id=body.playlist_id,
                       recurrence=body.recurrence, run_at=run_at, time_of_day=body.time_of_day, weekday=body.weekday,
                       timezone=body.timezone, enabled=body.enabled)
    s.next_run_at = compute_next(s)
    db.add(s); db.commit(); db.refresh(s); return schedule_dto(s)

@router.get("/schedules")
def list_schedules(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"items": [schedule_dto(s) for s in db.query(StreamSchedule).filter(StreamSchedule.owner_id == user.id).all()]}

@router.patch("/schedules/{sid}")
def patch_schedule(sid: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.get(StreamSchedule, sid)
    if not s or s.owner_id != user.id: raise HTTPException(404, "schedule not found")
    for f in ["name","action","playlist_id","recurrence","time_of_day","weekday","timezone","enabled"]:
        if f in body and body[f] is not None: setattr(s, f, body[f])
    if "run_at" in body and body["run_at"]:
        s.run_at = datetime.fromisoformat(body["run_at"].replace("Z", "+00:00"))
    s.next_run_at = compute_next(s); db.commit(); return schedule_dto(s)

@router.delete("/schedules/{sid}")
def delete_schedule(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.get(StreamSchedule, sid)
    if not s or s.owner_id != user.id: raise HTTPException(404, "schedule not found")
    db.delete(s); db.commit(); return {"ok": True}

# ---------------- live inputs ----------------
def input_status(li, db):
    age = None
    connected = False
    if li.last_heartbeat_at:
        age = (_now() - _aware(li.last_heartbeat_at)).total_seconds()
        connected = age <= 30
    return {"id": li.id, "name": li.name, "kind": li.kind, "ingest_url": li.ingest_url, "status": "connected" if connected else "disconnected",
            "quality": li.quality, "last_heartbeat_at": str(li.last_heartbeat_at) if li.last_heartbeat_at else None, "heartbeat_age_seconds": age}

@router.post("/inputs", status_code=201)
def create_input(body: InputCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = "svb_" + uuid.uuid4().hex
    li = LiveInput(owner_id=user.id, name=body.name, kind=body.kind, ingest_url=body.ingest_url, bridge_token_hash=sha256_hex(token))
    db.add(li); db.commit(); db.refresh(li)
    d = input_status(li, db); d["bridge_token"] = token  # shown once at creation
    return d

@router.get("/inputs")
def list_inputs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"items": [input_status(li, db) for li in db.query(LiveInput).filter(LiveInput.owner_id == user.id).all()]}

@router.get("/inputs/{iid}/status")
def get_input_status(iid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    li = db.get(LiveInput, iid)
    if not li or li.owner_id != user.id: raise HTTPException(404, "input not found")
    return input_status(li, db)

@router.post("/inputs/{iid}/heartbeat")
def input_heartbeat(iid: str, body: HeartbeatIn, req: Request, db: Session = Depends(get_db)):
    li = db.get(LiveInput, iid)
    if not li: raise HTTPException(404, "input not found")
    # bridge auth: X-Bridge-Token header OR user JWT
    bt = req.headers.get("X-Bridge-Token", "")
    authed = bt and hashlib.sha256(bt.encode()).hexdigest() == li.bridge_token_hash
    if not authed:
        auth = req.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            try:
                payload = decode_token(auth[7:]); u = db.get(User, payload.get("sub"))
                authed = bool(u and u.id == li.owner_id)
            except Exception: authed = False
    if not authed: raise HTTPException(401, "bridge token or owner auth required")
    li.last_heartbeat_at = _now(); li.quality = body.quality; li.status = body.status
    db.commit()
    return input_status(li, db)

# ---------------- monitoring ----------------
@router.get("/monitoring/overview")
def overview(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(Stream).filter(Stream.owner_id == user.id) if user.role != "admin" else db.query(Stream)
    streams = q.all()
    live = [s for s in streams if s.state in ("LIVE", "FALLBACK")]
    used = sum(m.size_bytes or 0 for m in db.query(MediaFile).filter(MediaFile.owner_id == user.id).all())
    wk = (db.query(StreamingWorker).filter(StreamingWorker.status == "LIVE").first())
    errors = db.query(StreamEvent).filter(StreamEvent.level == "error").order_by(StreamEvent.created_at.desc()).limit(10).all()
    dash = cap.capacity_dashboard(db)
    return {"total_streams": len(streams), "live_streams": len(live),
            "configured_streams": dash["configured_streams"], "active_streams": dash["active_streams"],
            "queued_streams": dash["queued_streams"], "available_slots": dash["available_slots"],
            "concurrent_limit": dash["limit"], "cloud_server_count": dash["cloud_servers"],
            "cpu_utilization_pct": dash["cpu_utilization_pct"], "ram_utilization_pct": dash["ram_utilization_pct"],
            "total_outbound_kbps": dash["total_outbound_kbps"],
            "estimated_monthly_expenditure_usd": dash["estimated_monthly_expenditure_usd"],
            "offline_streams": len([s for s in streams if s.state == "STOPPED"]),
            "failed_streams": len([s for s in streams if s.state == "FAILED"]),
            "current_bitrate_kbps": wk.bitrate_kbps if wk else 0, "current_resolution": wk.resolution if wk else "",
            "current_fps": wk.fps_actual if wk else 0,
            "storage_used_bytes": used, "storage_limit_bytes": settings.max_storage_gb * 1024 ** 3,
            "last_successful_reconnect_at": str(max((_aware(s.last_successful_reconnect_at) for s in streams if s.last_successful_reconnect_at), default=None)),
            "recent_errors": [{"stream_id": e.stream_id, "message": e.message, "created_at": str(e.created_at)} for e in errors],
            "provider": get_provider().name, "ffmpeg": ffmpeg_version(), "fake_ffmpeg": settings.fake_ffmpeg}

@router.get("/monitoring/streams/{sid}")
def monitoring_stream(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = own_stream(db, sid, user)
    d = stream_dto(db, s)
    d["events"] = [{"level": e.level, "kind": e.kind, "message": e.message, "created_at": str(e.created_at)}
                   for e in db.query(StreamEvent).filter(StreamEvent.stream_id == sid).order_by(StreamEvent.created_at.desc()).limit(50).all()]
    return d

@router.get("/monitoring/workers")
def workers(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(StreamingWorker).order_by(StreamingWorker.started_at.desc()).limit(50).all()
    import json as _j
    items = []
    for w in rows:
        try: hist = _j.loads(w.error_history or "[]")
        except Exception: hist = []
        items.append({"id": w.id, "stream_id": w.stream_id, "worker_host": w.worker_host, "status": w.status, "pid": w.process_pid,
                      "frames": w.frames, "dropped_frames": w.dropped_frames, "bitrate_kbps": w.bitrate_kbps, "fps_actual": w.fps_actual,
                      "resolution": w.resolution, "restart_count": w.restart_count,
                      "last_heartbeat_at": str(w.last_heartbeat_at) if w.last_heartbeat_at else None,
                      "lease_expires_at": str(w.lease_expires_at) if w.lease_expires_at else None, "errors": hist})
    return {"provider": get_provider().name, "capacity": get_provider().worker_capacity(),
            "ffmpeg_available": ffmpeg_available(), "ffmpeg_version": ffmpeg_version(), "fake_ffmpeg": settings.fake_ffmpeg,
            "items": items}

@router.get("/monitoring/logs")
def logs(limit: int = 100, level: str = "", stream_id: str = "", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(StreamEvent)
    if level: q = q.filter(StreamEvent.level == level)
    if stream_id: q = q.filter(StreamEvent.stream_id == stream_id)
    rows = q.order_by(StreamEvent.created_at.desc()).limit(limit).all()
    return {"items": [{"id": e.id, "stream_id": e.stream_id, "level": e.level, "kind": e.kind, "message": e.message, "created_at": str(e.created_at)} for e in rows]}

@router.get("/monitoring/analytics")
def analytics(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    streams = (db.query(Stream).filter(Stream.owner_id == user.id) if user.role != "admin" else db.query(Stream)).all()
    by_state = {}
    for s in streams: by_state[s.state] = by_state.get(s.state, 0) + 1
    events = db.query(StreamEvent).order_by(StreamEvent.created_at.desc()).limit(500).all()
    return {"by_state": by_state, "total_streams": len(streams),
            "total_errors": len([e for e in events if e.level == "error"]),
            "storage_used_bytes": sum(m.size_bytes or 0 for m in db.query(MediaFile).filter(MediaFile.owner_id == user.id).all()),
            "media_count": db.query(MediaFile).filter(MediaFile.owner_id == user.id).count()}

# ---------------- Phase 9: cloud provisioning, cost, alerts, backups, metrics ----------------
@router.get("/cloud/catalog")
def cloud_catalog(user: User = Depends(get_current_user)):
    from ..services.cost import catalog
    from ..core.cloud import get_provider
    return {"provider": get_provider().name, "configured": get_provider().configured(), **catalog()}

@router.post("/cloud/quote")
def cloud_quote(body: dict, user: User = Depends(get_current_user)):
    from ..services.provisioning import quote
    allowed = {k: body[k] for k in ("instance_type", "streams", "video_bitrate_kbps", "audio_bitrate_kbps", "storage_gb", "hours_per_day", "backup") if k in body}
    try: return quote(**allowed)
    except (ValueError, TypeError) as e: raise HTTPException(400, str(e))

@router.post("/cloud/provision")
def cloud_provision(body: dict, user: User = Depends(get_current_user)):
    from ..core.cloud import HetznerProvider
    from ..services.provisioning import provision, ProvisioningError
    if os.environ.get("STREAMVAULT_CLOUD_PROVIDER", "").lower() != "hetzner":
        raise HTTPException(501, "cloud provisioning disabled: set STREAMVAULT_CLOUD_PROVIDER=hetzner and HCLOUD_TOKEN on the server")
    if user.role != "admin": raise HTTPException(403, "provisioning requires an admin account")
    provider = HetznerProvider()
    try:
        result = provision(provider, name=body.get("name") or "streamvault-worker",
                           server_type=body.get("server_type") or "cpx31", image=body.get("image") or "ubuntu-24.04",
                           confirm=bool(body.get("confirm")), confirm_monthly_usd=body.get("confirm_monthly_usd"),
                           quote_kwargs={k: body[k] for k in ("instance_type", "streams", "video_bitrate_kbps", "audio_bitrate_kbps", "storage_gb", "hours_per_day") if k in body} or {"instance_type": body.get("server_type") or "cpx31"},
                           ssh_key_ids=None, labels={"streamvault": "worker"})
    except ProvisioningError as e:
        raise HTTPException(400, str(e))
    return result

@router.get("/cloud/servers")
def cloud_servers(user: User = Depends(get_current_user)):
    from ..core.cloud import HetznerProvider
    if not HetznerProvider().configured(): raise HTTPException(501, "HCLOUD_TOKEN not configured on server")
    try: return {"servers": HetznerProvider().list_servers()}
    except Exception as e: raise HTTPException(502, f"provider error: {str(e)[:300]}")

@router.get("/cloud/servers/{server_id}")
def cloud_server_get(server_id: str, user: User = Depends(get_current_user)):
    from ..core.cloud import HetznerProvider
    if not HetznerProvider().configured(): raise HTTPException(501, "HCLOUD_TOKEN not configured on server")
    try: return HetznerProvider().get_server(server_id)
    except Exception as e: raise HTTPException(502, f"provider error: {str(e)[:300]}")

@router.post("/cloud/servers/{server_id}/restart")
def cloud_server_restart(server_id: str, user: User = Depends(get_current_user)):
    if user.role != "admin": raise HTTPException(403, "admin required")
    from ..core.cloud import HetznerProvider
    if not HetznerProvider().configured(): raise HTTPException(501, "HCLOUD_TOKEN not configured on server")
    try: return HetznerProvider().reboot_server(server_id)
    except Exception as e: raise HTTPException(502, f"provider error: {str(e)[:300]}")

@router.delete("/cloud/servers/{server_id}")
def cloud_server_delete(server_id: str, user: User = Depends(get_current_user)):
    if user.role != "admin": raise HTTPException(403, "admin required")
    from ..core.cloud import HetznerProvider
    if not HetznerProvider().configured(): raise HTTPException(501, "HCLOUD_TOKEN not configured on server")
    try: HetznerProvider().delete_server(server_id); return {"ok": True, "deleted": server_id}
    except Exception as e: raise HTTPException(502, f"provider error: {str(e)[:300]}")

@router.get("/monitoring/cost-estimate")
def cost_estimate(instance_type: str = "cpx31", streams: int = 1, video_bitrate_kbps: int = 6000,
                  audio_bitrate_kbps: int = 192, storage_gb: float = 50, hours_per_day: float = 24,
                  user: User = Depends(get_current_user)):
    from ..services.cost import estimate
    try: return estimate(instance_type=instance_type, streams=streams, video_bitrate_kbps=video_bitrate_kbps,
                        audio_bitrate_kbps=audio_bitrate_kbps, storage_gb=storage_gb, hours_per_day=hours_per_day)
    except ValueError as e: raise HTTPException(400, str(e))

@router.get("/monitoring/alerts")
def alerts_list(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from ..services.alerts import evaluate_alerts
    items = evaluate_alerts(db)
    return {"alerts": items, "count": len(items)}

@router.post("/monitoring/alerts/notify")
def alerts_notify(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from ..services.alerts import evaluate_alerts, notify_webhook
    return notify_webhook(evaluate_alerts(db))

@router.post("/admin/backups", status_code=201)
def create_backup_endpoint(user: User = Depends(get_current_user)):
    if user.role != "admin": raise HTTPException(403, "admin required")
    from ..services.backup import create_backup
    try: return create_backup()
    except Exception as e: raise HTTPException(500, f"backup failed: {str(e)[:400]}")

@router.get("/admin/backups")
def list_backups_endpoint(user: User = Depends(get_current_user)):
    if user.role != "admin": raise HTTPException(403, "admin required")
    from ..services.backup import list_backups
    return {"items": list_backups()}

@router.get("/metrics")
def prometheus_metrics(db: Session = Depends(get_db)):
    """Prometheus text exposition for internal scrape over the compose network only."""
    from fastapi.responses import PlainTextResponse
    live = db.query(Stream).filter(Stream.state.in_(["LIVE", "FALLBACK"])).count()
    total = db.query(Stream).count()
    wk = db.query(StreamingWorker).filter(StreamingWorker.status == "LIVE").first()
    lines = [
        "# HELP streamvault_streams_live Live streams (worker-confirmed)",
        "# TYPE streamvault_streams_live gauge",
        f"streamvault_streams_live {live}",
        "# HELP streamvault_streams_total Configured streams",
        "# TYPE streamvault_streams_total gauge",
        f"streamvault_streams_total {total}",
        "# HELP streamvault_output_bitrate_kbps Current output bitrate",
        "# TYPE streamvault_output_bitrate_kbps gauge",
        f"streamvault_output_bitrate_kbps {wk.bitrate_kbps if wk else 0}",
        "# HELP streamvault_worker_restarts_total Worker restarts",
        "# TYPE streamvault_worker_restarts_total counter",
        f"streamvault_worker_restarts_total {sum(w.restart_count or 0 for w in db.query(StreamingWorker).all())}",
        "# HELP streamvault_streams_queued Queued streams awaiting capacity",
        "# TYPE streamvault_streams_queued gauge",
        f"streamvault_streams_queued {db.query(Stream).filter(Stream.state == 'QUEUED', Stream.desired_state == 'RUNNING').count()}",
        "# HELP streamvault_streams_active Placed streams holding reservations",
        "# TYPE streamvault_streams_active gauge",
        f"streamvault_streams_active {len(cap.active_streams(db))}",
        "# HELP streamvault_concurrent_limit Configured global concurrent-stream limit",
        "# TYPE streamvault_concurrent_limit gauge",
        f"streamvault_concurrent_limit {cap.effective_limit(db)}",
        "# HELP streamvault_cloud_servers_healthy Healthy registered cloud servers",
        "# TYPE streamvault_cloud_servers_healthy gauge",
        f"streamvault_cloud_servers_healthy {db.query(CloudServer).filter(CloudServer.status == 'HEALTHY').count()}",
        "# HELP streamvault_outbound_kbps Total outbound bitrate of live workers",
        "# TYPE streamvault_outbound_kbps gauge",
        f"streamvault_outbound_kbps {sum(w.bitrate_kbps or 0 for w in db.query(StreamingWorker).filter(StreamingWorker.status == 'LIVE').all())}",
    ]
    return PlainTextResponse("\n".join(lines) + "\n")

# ---------------- Phase 9 multi-stream capacity / fleet ----------------
def _worker_authed(req: Request, user) -> bool:
    """A worker host authenticates with the shared STREAMVAULT_WORKER_TOKEN
    (X-Worker-Token) over TLS; an admin JWT also works. No token configured
    => admin JWT only (registration then cannot be done unauthenticated)."""
    tok = req.headers.get("X-Worker-Token", "")
    if tok and settings.worker_token and tok == settings.worker_token: return True
    return bool(user and user.role == "admin")

@router.get("/monitoring/capacity")
def capacity_view(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Dashboard aggregation (§6). Non-admins see global capacity numbers but
    only their own queued stream identities."""
    d = cap.capacity_dashboard(db)
    if user.role != "admin":
        own = {s.id for s in db.query(Stream).filter(Stream.owner_id == user.id).all()}
        d["queued"] = [q for q in d["queued"] if q["id"] in own]
    return d

@router.get("/admin/capacity/limit")
def get_limit(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"limit": cap.effective_limit(db), "presets": list(cap.PRESET_LIMITS),
            "env_default": settings.max_concurrent_streams,
            "active": len(cap.active_streams(db))}

@router.put("/admin/capacity/limit")
def set_limit(body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Admin-defined maximum (presets 5/10/25/50 or any sane value). Raising the
    limit does NOT start anything by itself — the next worker tick re-evaluates
    capacity and promotes queued streams FIFO."""
    if user.role != "admin": raise HTTPException(403, "admin required")
    try: value = int(body.get("limit"))
    except Exception: raise HTTPException(400, "limit (integer) is required")
    try: cap.set_effective_limit(db, value)
    except ValueError as e: raise HTTPException(400, str(e))
    audit(db, user.id, "capacity.limit.set", "", str(value))
    record_event(db, stream_id="", user_id=user.id, level="system", kind="capacity_limit_changed",
                 message=f"global concurrent-stream limit set to {value}; workers will re-evaluate capacity on next tick")
    return {"limit": cap.effective_limit(db), "active": len(cap.active_streams(db)),
            "queued": db.query(Stream).filter(Stream.state == "QUEUED", Stream.desired_state == "RUNNING").count()}

@router.get("/cloud/registry-servers")
def registry_servers(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"items": [cap.server_dto(db, s) for s in db.query(CloudServer).order_by(CloudServer.created_at.asc()).all()]}

@router.post("/cloud/servers/register", status_code=201)
def register_server_endpoint(body: dict, req: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _worker_authed(req, user): raise HTTPException(403, "admin JWT or valid X-Worker-Token required")
    host_id = body.get("host_id") or body.get("worker_host") or ""
    if not host_id: raise HTTPException(400, "host_id is required")
    allowed = ("name", "provider", "provider_server_id", "instance_type", "vcpu", "ram_gb", "disk_gb",
               "disk_mbps", "network_egress_mbps", "monthly_egress_budget_gb", "max_worker_slots",
               "monthly_cost_usd", "cpu_util_pct", "ram_util_pct", "ffmpeg_process_count")
    kw = {k: body[k] for k in allowed if k in body}
    try: s = cap.register_server(db, host_id, **kw)
    except ValueError as e: raise HTTPException(400, str(e))
    audit(db, user.id or "worker", "cloud.server.register", s.id, host_id)
    return cap.server_dto(db, s)

@router.post("/cloud/servers/{server_id}/heartbeat")
def server_heartbeat_endpoint(server_id: str, body: dict, req: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _worker_authed(req, user): raise HTTPException(403, "admin JWT or valid X-Worker-Token required")
    s = db.get(CloudServer, server_id)
    if not s: raise HTTPException(404, "server not found")
    for f in ("cpu_util_pct", "ram_util_pct", "ffmpeg_process_count"):
        if f in body and body[f] is not None: setattr(s, f, body[f])
    s.last_heartbeat_at = _now(); s.updated_at = _now()
    if s.status == "REGISTERING": s.status = "HEALTHY"
    db.commit()
    return cap.server_dto(db, s)

@router.post("/cloud/servers/{server_id}/drain")
def drain_endpoint(server_id: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "admin": raise HTTPException(403, "admin required")
    s = db.get(CloudServer, server_id)
    if not s: raise HTTPException(404, "server not found")
    cap.drain_server(db, s, drain=bool(body.get("draining", True)))
    audit(db, user.id, "cloud.server.drain", s.id, str(s.draining))
    return cap.server_dto(db, s)

@router.post("/cloud/servers/sync")
def sync_servers_endpoint(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Worker discovery: pull the provider's server list into the registry."""
    if user.role != "admin": raise HTTPException(403, "admin required")
    provider = get_provider()
    if hasattr(provider, "list_servers") and provider.name != "local":
        if not provider.configured(): raise HTTPException(501, "cloud provider not configured")
    try: return cap.sync_cloud_servers(db, provider)
    except Exception as e: raise HTTPException(502, f"provider error: {str(e)[:300]}")

def _scale_dto(r: ScaleRequest):
    return {"id": r.id, "status": r.status, "reason": r.reason, "instance_type": r.instance_type,
            "estimated_monthly_usd": r.estimated_monthly_usd, "requested_by": r.requested_by,
            "decided_by": r.decided_by, "provider_server_id": r.provider_server_id,
            "cloud_server_id": r.cloud_server_id, "error": r.error,
            "created_at": str(r.created_at) if r.created_at else None}

@router.get("/cloud/scale-requests")
def list_scale_requests(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "admin": raise HTTPException(403, "admin required")
    rows = db.query(ScaleRequest).order_by(ScaleRequest.created_at.desc()).limit(50).all()
    return {"items": [_scale_dto(r) for r in rows]}

@router.post("/cloud/scale-requests", status_code=201)
def create_scale_request_endpoint(body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Manual demand signal. Creates a PENDING_APPROVAL request only."""
    if user.role != "admin": raise HTTPException(403, "admin required")
    r = cap.maybe_request_scaleout(db, (body.get("reason") or "manual request")[:500])
    if not r:
        r = ScaleRequest(status="PENDING_APPROVAL", instance_type=body.get("instance_type") or settings.scale_instance_type,
                         estimated_monthly_usd=float(body.get("estimated_monthly_usd") or 0),
                         requested_by=user.email, reason=(body.get("reason") or "manual request")[:1000])
        db.add(r); db.commit(); db.refresh(r)
    return _scale_dto(r)

@router.post("/cloud/scale-requests/{rid}/approve")
def approve_scale_request(rid: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Explicit admin approval = the confirmation provisioning requires.
    With a configured Hetzner provider this provisions + registers the new
    server (capacity from the pricing catalog). With the local provider it
    only records APPROVED — no machine is invented; register the real new
    worker host when it exists and queued streams will place onto it."""
    if user.role != "admin": raise HTTPException(403, "admin required")
    r = db.get(ScaleRequest, rid)
    if not r: raise HTTPException(404, "scale request not found")
    if r.status not in ("PENDING_APPROVAL", "APPROVED"): raise HTTPException(409, f"request is {r.status}")
    r.decided_by = user.email; r.updated_at = _now()
    provider_name = os.environ.get("STREAMVAULT_CLOUD_PROVIDER", "").lower()
    if provider_name != "hetzner":
        r.status = "APPROVED"; db.commit()
        audit(db, user.id, "cloud.scale.approve", r.id, "approved (local provider: no machine created)")
        return {**_scale_dto(r), "note": "Approved. Local provider does not create machines — provision/register the new worker host, then queued streams place automatically."}
    from ..core.cloud import HetznerProvider
    from ..services.provisioning import provision, ProvisioningError
    from ..services.cost import estimate as cost_estimate, load_pricing
    provider = HetznerProvider()
    if not provider.configured(): raise HTTPException(501, "HCLOUD_TOKEN not configured on server")
    server_type = body.get("instance_type") or r.instance_type
    q = cost_estimate(instance_type=server_type, streams=int(body.get("streams") or 1))
    r.estimated_monthly_usd = q["monthly_total_usd"]; r.instance_type = server_type; r.status = "PROVISIONING"; db.commit()
    try:
        result = provision(provider, name=body.get("name") or "streamvault-worker",
                           server_type=server_type, image=body.get("image") or "ubuntu-24.04",
                           confirm=True, confirm_monthly_usd=q["monthly_total_usd"],
                           quote_kwargs={"instance_type": server_type, "streams": int(body.get("streams") or 1)})
    except ProvisioningError as e:
        r.status = "FAILED"; r.error = str(e); db.commit(); raise HTTPException(400, str(e))
    if result.get("state") != "READY":
        r.status = "FAILED"; r.error = str(result.get("error") or result); db.commit()
        return {**_scale_dto(r), "provision": result}
    inst = load_pricing()["instances"].get(server_type, {})
    srv = cap.register_server(db, f"hetzner:{result['server_id']}", name=body.get("name") or "streamvault-worker",
                              provider="hetzner", provider_server_id=str(result["server_id"]),
                              instance_type=server_type, vcpu=inst.get("vcpu", 0), ram_gb=inst.get("ram_gb", 0),
                              disk_gb=inst.get("disk_gb", 0),
                              monthly_egress_budget_gb=(inst.get("included_egress_tb", 0) or 0) * 1000,
                              monthly_cost_usd=q["compute_usd"])
    r.status = "PROVISIONED"; r.provider_server_id = str(result["server_id"]); r.cloud_server_id = srv.id; db.commit()
    audit(db, user.id, "cloud.scale.provisioned", r.id, f"server {result['server_id']}")
    return {**_scale_dto(r), "provision": {"state": result["state"], "ipv4_address": result.get("ipv4_address")}}

@router.post("/cloud/scale-requests/{rid}/reject")
def reject_scale_request(rid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "admin": raise HTTPException(403, "admin required")
    r = db.get(ScaleRequest, rid)
    if not r: raise HTTPException(404, "scale request not found")
    r.status = "REJECTED"; r.decided_by = user.email; r.updated_at = _now(); db.commit()
    audit(db, user.id, "cloud.scale.reject", r.id, "")
    return _scale_dto(r)

@router.get("/monitoring/fleet-cost")
def fleet_cost(servers: str = "cpx41", streams_per_server: int = 1, video_bitrate_kbps: int = 6000,
               audio_bitrate_kbps: int = 192, storage_gb: float = 50,
               user: User = Depends(get_current_user)):
    from ..services.cost import fleet_estimate
    try: return fleet_estimate(servers=[s.strip() for s in servers.split(",") if s.strip()],
                               streams_per_server=streams_per_server, video_bitrate_kbps=video_bitrate_kbps,
                               audio_bitrate_kbps=audio_bitrate_kbps, storage_gb=storage_gb)
    except ValueError as e: raise HTTPException(400, str(e))

@router.get("/monitoring/benchmarks")
def list_benchmarks(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(BenchmarkResult).order_by(BenchmarkResult.created_at.desc()).limit(50).all()
    return {"items": [{"id": b.id, "profile": b.profile, "streams_count": b.streams_count, "cpu_pct": b.cpu_pct,
                       "ram_mb": b.ram_mb, "avg_bitrate_kbps": b.avg_bitrate_kbps, "network_out_mbps": b.network_out_mbps,
                       "dropped_frames": b.dropped_frames, "frames": b.frames, "duration_seconds": b.duration_seconds,
                       "host": b.host, "notes": b.notes, "created_at": str(b.created_at)} for b in rows]}

@router.post("/admin/benchmarks/run", status_code=201)
def run_benchmark_endpoint(body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Run a measured FFmpeg benchmark on THIS host (admin only, time-boxed).
    Results are persisted — capacity profiles must be recalibrated from these,
    never assumed. Use the smallest representative resolution first."""
    if user.role != "admin": raise HTTPException(403, "admin required")
    from ..services.benchmark import run_benchmark
    profile = body.get("profile") or "720p"
    streams = int(body.get("streams") or 1)
    seconds = float(body.get("seconds") or 20)
    if streams < 1 or streams > 8: raise HTTPException(400, "streams must be 1..8")
    if seconds < 3 or seconds > 120: raise HTTPException(400, "seconds must be 3..120")
    try:
        res = run_benchmark(profile=profile, streams=streams, seconds=seconds)
    except Exception as e:
        raise HTTPException(502, f"benchmark failed: {str(e)[:400]}")
    row = BenchmarkResult(profile=res["profile"], streams_count=res["streams_count"], cpu_pct=res["cpu_pct"],
                          ram_mb=res["ram_mb"], avg_bitrate_kbps=res["avg_bitrate_kbps"],
                          network_out_mbps=res["network_out_mbps"], dropped_frames=res["dropped_frames"],
                          frames=res["frames"], duration_seconds=res["duration_seconds"], host=res["host"],
                          notes=res["notes"])
    db.add(row); db.commit(); db.refresh(row)
    audit(db, user.id, "benchmark.run", row.id, f"{profile}x{streams}")
    return {"id": row.id, **res}

# ---------------- websockets ----------------
async def _ws_runner(ws: WebSocket, channel: str, user_id: str):
    await ws.accept()
    queue = asyncio.Queue()
    loop = asyncio.get_event_loop()
    def cb(payload):
        try: loop.call_soon_threadsafe(queue.put_nowait, payload)
        except Exception: pass
    unsub = broker.subscribe(channel, cb)
    try:
        await ws.send_json({"type": "connected", "channel": channel})
        while True:
            try:
                payload = await asyncio.wait_for(queue.get(), timeout=20)
                await ws.send_json(payload)
            except asyncio.TimeoutError:
                await ws.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
    finally:
        unsub()
        try: await ws.close()
        except Exception: pass

def _ws_user(ws: WebSocket, db):
    token = ws.query_params.get("token", "")
    if not token: raise HTTPException(401, "token required")
    payload = decode_token(token)
    u = db.get(User, payload.get("sub"))
    if not u: raise HTTPException(401, "user not found")
    return u

@router.websocket("/ws/streams/{sid}")
async def ws_stream(ws: WebSocket, sid: str, db: Session = Depends(get_db)):
    try: _ws_user(ws, db)
    except Exception: await ws.close(code=4401); return
    await _ws_runner(ws, f"stream:{sid}", sid)

@router.websocket("/ws/system")
async def ws_system(ws: WebSocket, db: Session = Depends(get_db)):
    try: _ws_user(ws, db)
    except Exception: await ws.close(code=4401); return
    await _ws_runner(ws, "system", "system")
