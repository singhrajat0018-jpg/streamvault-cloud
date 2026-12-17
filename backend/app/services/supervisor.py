"""Supervisor: owns worker lifecycle, DB leases, heartbeats, auto-restart, live-input fallback.
DB is the source of truth — this in-RAM map is only a runtime cache rebuilt by reconcile()."""
import os, json, tempfile, threading, time, socket, signal
from datetime import datetime, timezone, timedelta

from ..core.config import settings, effective_worker_id
from ..core.database import SessionLocal
from ..core.security import decrypt_secret, scrub
from ..core.broker import broker
from ..models import Stream, StreamDestination, StreamCredential, MediaFile, PlaylistItem, StreamingWorker, LiveInput
from ..streaming.worker import FFmpegWorker, build_ffmpeg_argv, profile_dims, classify_ffmpeg_lines
from ..streaming.playlist_engine import ordered_media_ids
from ..streaming.state_machine import can_transition
from .storage import storage
from .events import record_event

def _now(): return datetime.now(timezone.utc)
def _aware(dt):
    return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

class Supervisor:
    def __init__(self, host=None):
        self.host = host or effective_worker_id()
        self.workers = {}            # stream_id -> FFmpegWorker
        self._lock = threading.RLock()
        self._restart_at = {}        # stream_id -> (when_ts, attempt)
        self._restart_times = {}     # stream_id -> [ts,...] restart budget window (audit C4)
        self._tmpdirs = {}
        self._thread = None
        self._stop = threading.Event()
        self._hostname = socket.gethostname()

    # ---------- lease ----------
    def acquire_lease(self, db, stream) -> StreamingWorker:
        now = _now()
        row = (db.query(StreamingWorker).filter(StreamingWorker.stream_id == stream.id)
               .order_by(StreamingWorker.started_at.desc()).first())
        if row and _aware(row.lease_expires_at) and _aware(row.lease_expires_at) > now and row.worker_host != self.host and row.status not in ("STOPPED", "FAILED"):
            raise RuntimeError(f"stream {stream.id} is leased by worker {row.worker_host}")
        if not row:
            row = StreamingWorker(stream_id=stream.id, worker_host=self.host, status="STARTING")
            db.add(row)
        row.worker_host = self.host; row.status = "STARTING"
        row.lease_epoch = (row.lease_epoch or 0) + 1  # fencing token: stale owners' callbacks are ignored
        row.lease_expires_at = now + timedelta(seconds=settings.lease_seconds)
        row.last_heartbeat_at = now
        db.commit(); db.refresh(row)
        return row

    def release_lease(self, db, stream_id, status="STOPPED"):
        row = (db.query(StreamingWorker).filter(StreamingWorker.stream_id == stream_id)
               .order_by(StreamingWorker.started_at.desc()).first())
        if row:
            row.status = status; row.lease_expires_at = _now(); row.last_heartbeat_at = _now(); db.commit()

    # ---------- state helper ----------
    def _set_state(self, db, stream, nxt, *, error=""):
        if stream.state != nxt and can_transition(stream.state, nxt):
            stream.state = nxt
        elif stream.state != nxt:
            stream.state = nxt  # supervisor is authoritative for recovery paths; API uses strict machine
        if error: stream.last_error = error[:1000]
        stream.last_heartbeat_at = _now(); stream.updated_at = _now()
        db.commit()

    # ---------- source resolution ----------
    def _resolve(self, db, stream, source_kind):
        """Returns (kind, media_paths, live_url). kind: playlist|single|live"""
        if source_kind == "live":
            li = db.get(LiveInput, stream.live_input_id) if stream.live_input_id else None
            url = (li.ingest_url if li else "") or "rtmp://127.0.0.1/live/incoming"
            return "live", [], url
        playlist_id = stream.fallback_playlist_id if source_kind == "fallback" else stream.playlist_id
        if playlist_id:
            items = db.query(PlaylistItem).filter(PlaylistItem.playlist_id == playlist_id).all()
            ids = ordered_media_ids([{"media_id": i.media_id, "position": i.position, "repeat_count": i.repeat_count} for i in items])
            paths = []
            for mid in ids:
                m = db.get(MediaFile, mid)
                if m and m.status == "ready":
                    paths.append(storage.materialize(m.storage_key, self._tmpdir(stream.id)))
            if paths: return "playlist", paths, ""
        if stream.media_id:
            m = db.get(MediaFile, stream.media_id)
            if m: return "single", [storage.materialize(m.storage_key, self._tmpdir(stream.id))], ""
        raise ValueError("no playable media resolved for stream")

    def _tmpdir(self, stream_id):
        if stream_id not in self._tmpdirs:
            self._tmpdirs[stream_id] = tempfile.mkdtemp(prefix=f"sv-{stream_id[:8]}-")
        return self._tmpdirs[stream_id]

    # ---------- start / stop ----------
    def start_stream(self, db, stream, source_kind=None) -> dict:
        with self._lock:
            if stream.id in self.workers and self.workers[stream.id].alive:
                return {"already_running": True, "pid": self.workers[stream.id].pid}  # idempotent
            self._reap_stale_pid(db, stream.id)
            dest = db.query(StreamDestination).filter(StreamDestination.stream_id == stream.id).first()
            cred = db.query(StreamCredential).filter(StreamCredential.stream_id == stream.id).first()
            if not dest or not cred:
                self._set_state(db, stream, "FAILED", error="destination/credential not configured")
                raise ValueError("stream destination and stream key are required")
            kind = source_kind or (stream.current_source if stream.current_source in ("fallback",) else
                                   ("live" if stream.source_mode in ("live_input", "local_bridge") else "playlist"))
            mpaths, live_url = None, ""
            rkind, mpaths, live_url = self._resolve(db, stream, "live" if kind == "live" else ("fallback" if kind == "fallback" else "playlist"))
            w, h = profile_dims(stream)
            key = decrypt_secret(cred.stream_key_enc)
            dest_url = f"{dest.ingest_url.rstrip('/')}/{key}"
            argv, _ = build_ffmpeg_argv(source_kind=rkind, media_paths=mpaths, live_input_url=live_url,
                                        dest_url=dest_url, width=w, height=h, fps=stream.fps or 30,
                                        video_kbps=stream.video_bitrate_kbps or 6000,
                                        audio_kbps=stream.audio_bitrate_kbps or 192,
                                        encoder=stream.encoder or settings.encoder,
                                        tmpdir=self._tmpdir(stream.id), loop=True)
            row = self.acquire_lease(db, stream)
            stream.current_source = "fallback" if rkind == "playlist" and kind == "fallback" else ("live" if rkind == "live" else "playlist")
            if (stream.yt_status or "") not in ("YOUTUBE_LIVE", "YOUTUBE_TESTING"):
                stream.yt_status = "RTMPS_CONNECTING"  # ingestion pending; public LIVE needs API evidence (9E)
            self._set_state(db, stream, "CONNECTING")
            record_event(db, stream_id=stream.id, level="system", kind="worker_starting",
                         message=f"worker starting source={stream.current_source} profile={stream.profile}", secrets=[key])

            epoch = row.lease_epoch or 0
            def on_metrics(st, sid=stream.id):
                sdb = SessionLocal()
                try:
                    s = sdb.get(Stream, sid); wk = (sdb.query(StreamingWorker).filter(StreamingWorker.stream_id == sid)
                                                    .order_by(StreamingWorker.started_at.desc()).first())
                    if wk and (wk.lease_epoch or 0) != epoch:
                        return  # fenced: a newer lease owns this stream now
                    if s:
                        s.last_frame_at = _now(); s.last_heartbeat_at = _now()
                        # LIVE requires advancing frames AND positive bitrate output (audit H1)
                        if s.state in ("CONNECTING", "STARTING", "RECONNECTING", "FALLBACK") and st.get("frames", 0) > 0 and st.get("bitrate_kbps", 0) > 0:
                            _prev = s.state
                            s.state = "LIVE" if s.current_source != "fallback" else "FALLBACK"
                            if (s.yt_status or "") not in ("YOUTUBE_LIVE", "YOUTUBE_TESTING"):
                                s.yt_status = "INGESTING"  # ffmpeg frames verified; YouTube-public status still unverified without API
                            if _prev == "RECONNECTING": s.last_successful_reconnect_at = _now()
                            if not s.started_at: s.started_at = _now()
                        s.updated_at = _now()
                    if wk:
                        wk.frames = st.get("frames", wk.frames); wk.fps_actual = st.get("fps", 0)
                        wk.bitrate_kbps = st.get("bitrate_kbps", 0); wk.resolution = f"{w}x{h}"
                        wk.last_heartbeat_at = _now(); wk.status = "LIVE"
                        wk.lease_expires_at = _now() + timedelta(seconds=settings.lease_seconds)
                    sdb.commit()
                    broker.publish(f"stream:{sid}", {"type": "metrics", "stream_id": sid, "state": (s.state if s else ""),
                                                     "frames": st.get("frames"), "fps": st.get("fps"), "bitrate_kbps": st.get("bitrate_kbps")})
                except Exception: pass
                finally: sdb.close()

            def on_exit(rc, lines, sid=stream.id):
                sdb = SessionLocal()
                try:
                    s = sdb.get(Stream, sid)
                    if s and s.desired_state == "RUNNING" and s.auto_recover:
                        s.state = "RECONNECTING"; s.error_count = (s.error_count or 0) + 1
                        wk = (sdb.query(StreamingWorker).filter(StreamingWorker.stream_id == sid)
                              .order_by(StreamingWorker.started_at.desc()).first())
                        hist = []
                        try: hist = json.loads(wk.error_history or "[]")
                        except Exception: pass
                        if wk: wk.restart_count = (wk.restart_count or 0) + 1
                        hist.append({"rc": rc, "at": str(_now()), "tail": scrub("\n".join(lines[-5:]), key)[:800]})
                        if wk: wk.error_history = json.dumps(hist[-10:])
                        s.last_error = scrub("\n".join(lines[-5:]), key)[:800]
                        s.last_successful_reconnect_at = s.last_successful_reconnect_at  # unchanged until frames resume
                        sdb.commit()
                        attempt = (wk.restart_count if wk else 1)
                        # terminal failure: rejected credentials or restart budget exhausted — never loop forever (audit C4)
                        now_ts = time.time()
                        times = [t for t in self._restart_times.get(sid, []) if now_ts - t < 3600]
                        times.append(now_ts); self._restart_times[sid] = times
                        if classify_ffmpeg_lines(lines) == "auth_failed":
                            s.state = "FAILED"; s.desired_state = "STOPPED"
                            s.last_error = "destination rejected the stream key (auth/handshake failure) — fix the key, then start again"
                            sdb.commit()
                            record_event(sdb, stream_id=sid, level="error", kind="destination_failed",
                                         message="YouTube/RTMPS rejected credentials; not restarting. Correct the stream key, then start the stream.", secrets=[key])
                        elif len(times) > settings.max_restarts_per_hour:
                            s.state = "FAILED"; s.desired_state = "STOPPED"
                            s.last_error = f"restart budget exhausted ({settings.max_restarts_per_hour}/h) — manual start required after cooldown"
                            sdb.commit()
                            record_event(sdb, stream_id=sid, level="error", kind="restart_budget_exhausted",
                                         message=f"worker restart budget exceeded ({len(times)} restarts in 1h); stream marked FAILED. Operator action required.", secrets=[key])
                        else:
                            delay = min(60, 5 * (2 ** min(attempt - 1, 4)))
                            self._restart_at[sid] = (time.time() + delay, attempt)
                            record_event(sdb, stream_id=sid, level="error", kind="worker_exited",
                                         message=f"ffmpeg exited rc={rc}; restart #{attempt} in {delay}s. tail: {s.last_error}", secrets=[key])
                    elif s:
                        s.state = "STOPPED"; sdb.commit()
                except Exception: pass
                finally: sdb.close()

            def on_log(level, msg, sid=stream.id):
                sdb = SessionLocal()
                try: record_event(sdb, stream_id=sid, level=level, kind="worker_log", message=msg, secrets=[key])
                except Exception: pass
                finally: sdb.close()

            worker = FFmpegWorker(stream.id, on_metrics, on_exit, on_log)
            pid = worker.start(argv, secrets=[key])
            self.workers[stream.id] = worker
            row.process_pid = pid; db.commit()
            return {"already_running": False, "pid": pid, "source": stream.current_source}

    def stop_stream(self, db, stream):
        with self._lock:
            w = self.workers.pop(stream.id, None)
            if w: w.stop()
            self._restart_at.pop(stream.id, None)
            self.release_lease(db, stream.id, status="STOPPED")
            self._set_state(db, stream, "STOPPED")
            record_event(db, stream_id=stream.id, level="info", kind="worker_stopped", message="worker stopped (graceful SIGTERM)")

    def restart_stream(self, db, stream):
        src = stream.current_source
        self.stop_stream(db, stream)
        stream.state = "QUEUED"; db.commit()
        return self.start_stream(db, stream, source_kind=("fallback" if src == "fallback" else None))

    # ---------- reconciliation + tick ----------
    def reconcile(self):
        db = SessionLocal()
        try:
            running = db.query(Stream).filter(Stream.desired_state == "RUNNING").all()
            for s in running:
                try:
                    if s.id not in self.workers or not self.workers[s.id].alive:
                        self.start_stream(db, s)
                        record_event(db, stream_id=s.id, level="system", kind="reconciled", message="reconciled RUNNING stream after restart")
                except Exception as e:
                    record_event(db, stream_id=s.id, level="error", kind="reconcile_failed", message=str(e)[:500])
            stopped = db.query(Stream).filter(Stream.desired_state == "STOPPED").all()
            for s in stopped:
                if s.id in self.workers and self.workers[s.id].alive:
                    self.stop_stream(db, s)
        finally: db.close()

    def tick(self):
        db = SessionLocal()
        try:
            now_t = time.time()
            for sid, (when, attempt) in list(self._restart_at.items()):
                if when <= now_t:
                    s = db.get(Stream, sid)
                    if s and s.desired_state == "RUNNING":
                        del self._restart_at[sid]
                        try: self.start_stream(db, s)
                        except Exception as e: record_event(db, stream_id=sid, level="error", kind="restart_failed", message=str(e)[:500])
                    else: self._restart_at.pop(sid, None)
            # live-input fallback / switch-back
            live_streams = db.query(Stream).filter(Stream.source_mode.in_(["live_input", "local_bridge"]),
                                                   Stream.desired_state == "RUNNING").all()
            for s in live_streams:
                li = db.get(LiveInput, s.live_input_id) if s.live_input_id else None
                fresh = li and _aware(li.last_heartbeat_at) and (_now() - _aware(li.last_heartbeat_at)).total_seconds() <= (s.input_timeout_seconds or 30)
                if not fresh and s.fallback_playlist_id and s.current_source == "live":
                    record_event(db, stream_id=s.id, level="warning", kind="input_lost", message="live input heartbeat lost — activating fallback playlist")
                    # keep desired RUNNING; swap source in-process
                    w = self.workers.pop(s.id, None)
                    if w: w.stop()
                    s.current_source = "fallback"; db.commit()
                    try: self.start_stream(db, s, source_kind="fallback")
                    except Exception as e: record_event(db, stream_id=s.id, level="error", kind="fallback_failed", message=str(e)[:500])
                elif fresh and s.current_source == "fallback":
                    record_event(db, stream_id=s.id, level="info", kind="input_restored", message="live input restored — switching back to primary")
                    w = self.workers.pop(s.id, None)
                    if w: w.stop()
                    s.current_source = "live"; db.commit()
                    try: self.start_stream(db, s, source_kind="live")
                    except Exception as e: record_event(db, stream_id=s.id, level="error", kind="restore_failed", message=str(e)[:500])
            self._reconcile_desired(db)
            self._stall_watchdog(db)
            # lease/heartbeat renewal for owned workers
            for sid, w in list(self.workers.items()):
                wk = (db.query(StreamingWorker).filter(StreamingWorker.stream_id == sid)
                      .order_by(StreamingWorker.started_at.desc()).first())
                if wk and w.alive:
                    wk.last_heartbeat_at = _now(); wk.lease_expires_at = _now() + timedelta(seconds=settings.lease_seconds); db.commit()
        finally: db.close()

    def _reconcile_desired(self, db):
        """Continuous reconciliation: DB desired_state is truth; workers converge to it every tick.
        This is what makes scheduler/API-only desired_state changes take effect without a supervisor restart."""
        now_t = time.time()
        for s in db.query(Stream).filter(Stream.desired_state == "RUNNING").all():
            if s.id in self.workers and self.workers[s.id].alive: continue
            if s.id in self._restart_at and self._restart_at[s.id][0] > now_t: continue
            if s.state == "FAILED": continue  # terminal: operator must act (auth failure / budget)
            try: self.start_stream(db, s)
            except Exception as e:
                self._restart_at[s.id] = (now_t + 60, 0)
                record_event(db, stream_id=s.id, level="error", kind="reconcile_failed", message=str(e)[:400])
        for s in db.query(Stream).filter(Stream.desired_state == "STOPPED").all():
            if s.id in self.workers and self.workers[s.id].alive:
                self.stop_stream(db, s)

    def _stall_watchdog(self, db):
        """No advancing frames while supposedly LIVE => classify OUTPUT_STALLED, recycle the process once."""
        for sid, w in list(self.workers.items()):
            if not w.alive: continue
            s = db.get(Stream, sid)
            if not s or s.state not in ("LIVE", "FALLBACK"): continue
            lf = _aware(s.last_frame_at)
            if lf and (_now() - lf).total_seconds() > settings.stall_seconds:
                w.output_state = "OUTPUT_STALLED"
                record_event(db, stream_id=sid, level="error", kind="ffmpeg_stalled",
                             message=f"no output frames for >{settings.stall_seconds}s (OUTPUT_STALLED) — recycling encoder process")
                self.workers.pop(sid, None)
                try: w.stop()
                except Exception: pass
                s.state = "RECONNECTING"; db.commit()
                self._restart_at[sid] = (time.time() + 5, 1)

    def _reap_stale_pid(self, db, stream_id):
        """Kill an orphaned FFmpeg from a dead supervisor on THIS host before starting a replacement (audit C6)."""
        if stream_id in self.workers and self.workers[stream_id].alive: return
        try:
            row = (db.query(StreamingWorker).filter(StreamingWorker.stream_id == stream_id)
                   .order_by(StreamingWorker.started_at.desc()).first())
            if not row or not row.process_pid or row.process_pid == os.getpid(): return
            if not (row.worker_host or "").startswith(self._hostname): return
            if _aware(row.lease_expires_at) and _aware(row.lease_expires_at) > _now(): return
            os.kill(row.process_pid, signal.SIGTERM)
            record_event(db, stream_id=stream_id, level="warning", kind="orphan_reaped",
                         message=f"terminated stale ffmpeg pid={row.process_pid} from previous supervisor on this host")
        except ProcessLookupError:
            pass
        except Exception:
            pass

    def run_forever(self):
        self.reconcile()
        while not self._stop.is_set():
            try: self.tick()
            except Exception: pass
            self._stop.wait(5)

    def start_background(self):
        if self._thread and self._thread.is_alive(): return
        self._thread = threading.Thread(target=self.run_forever, daemon=True); self._thread.start()

supervisor = Supervisor()
