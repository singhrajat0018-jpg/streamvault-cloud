"""FFmpegWorker: one subprocess per stream, argv-array spawn, stderr stats parsing,
heartbeat + metrics callbacks into DB. Never shell strings, never logs the stream key."""
import os, re, sys, json, subprocess, threading, tempfile, shutil
from datetime import datetime, timezone

from ..core.config import settings, PROFILES
from ..core.security import scrub
from .playlist_engine import concat_list

STATS_RE = re.compile(r"frame=\s*(\d+).*?fps=\s*([\d.]+).*?bitrate=\s*([\d.]+)\s*kbits/s")

def parse_ffmpeg_stats(line: str):
    if not line or "bitrate=N/A" in line: return None
    m = STATS_RE.search(line)
    if not m: return None
    return {"frames": int(m.group(1)), "fps": float(m.group(2)), "bitrate_kbps": float(m.group(3))}

_AUTH_FAIL_RE = re.compile(r"(403|Forbidden|Unauthorized|invalid stream key|handshake failed|authentication failed)", re.I)
def classify_ffmpeg_lines(lines) -> str:
    """Returns 'auth_failed' when output handshake was rejected (e.g. bad YouTube key), else 'exited'."""
    text = "\n".join(str(x) for x in (lines or []))
    return "auth_failed" if _AUTH_FAIL_RE.search(text) else "exited"

OUTPUT_STATES = ("PROCESS_RUNNING", "INPUT_READING", "ENCODING", "OUTPUT_CONNECTING", "OUTPUT_ACTIVE", "OUTPUT_STALLED", "OUTPUT_FAILED")

def profile_dims(stream) -> tuple:
    p = PROFILES.get(getattr(stream, "profile", "1080p") or "1080p")
    if getattr(stream, "profile", "") == "custom" and stream.custom_width and stream.custom_height:
        return stream.custom_width, stream.custom_height
    return (p or PROFILES["1080p"])["width"], (p or PROFILES["1080p"])["height"]

def build_ffmpeg_argv(*, source_kind: str, media_paths, live_input_url: str, dest_url: str,
                      width: int, height: int, fps: int, video_kbps: int, audio_kbps: int,
                      encoder: str, tmpdir: str, loop: bool = True):
    """Returns (argv, concat_path_or_None). dest_url already contains '/'+key — secret, caller must not log argv."""
    bin_path = [sys.executable, "-m", "app.streaming.fake_ffmpeg"] if settings.fake_ffmpeg else [settings.ffmpeg_bin]
    if settings.fake_ffmpeg:
        return bin_path + ["-re", "-i", "FAKE", "-f", "flv", dest_url], None
    argv = [settings.ffmpeg_bin, "-hide_banner", "-loglevel", "info", "-stats_period", "1"]
    concat_path = None
    if source_kind == "live":
        argv += ["-i", live_input_url]
    elif source_kind == "single":
        argv += (["-stream_loop", "-1"] if loop else []) + ["-re", "-i", media_paths[0]]
    else:  # playlist (also fallback) — infinite concat loop, one process, continuous timestamps
        concat_path = os.path.join(tmpdir, "playlist.txt")
        with open(concat_path, "w", encoding="utf-8") as f:
            f.write(concat_list(media_paths))
        argv += (["-stream_loop", "-1"] if loop else []) + ["-f", "concat", "-safe", "0", "-re", "-i", concat_path]
    vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p"
    argv += ["-vf", vf, "-af", "aresample=44100", "-c:v", encoder, "-preset", "veryfast",
             "-b:v", f"{video_kbps}k", "-maxrate", f"{video_kbps}k", "-bufsize", f"{video_kbps*2}k",
             "-g", str(fps * 2), "-keyint_min", str(fps * 2), "-c:a", "aac", "-b:a", f"{audio_kbps}k",
             "-ar", "44100", "-f", "flv", dest_url]
    return argv, concat_path

class FFmpegWorker:
    def __init__(self, stream_id, on_metrics, on_exit, on_log):
        self.stream_id = stream_id
        self.on_metrics = on_metrics   # callable(dict) -> None  (DB update)
        self.on_exit = on_exit         # callable(rc:int, last_lines:list)
        self.on_log = on_log           # callable(level, msg)
        self.proc = None
        self.pid = None
        self.started_at = None
        self._t = None
        self._stopping = threading.Event()
        self.last_lines = []
        self._secrets = []
        self.output_state = "PROCESS_RUNNING"
        self.last_stats_at = None
        self.frames_seen = 0

    def start(self, argv, secrets=()):
        self._secrets = list(secrets)
        self._stopping.clear()
        self.last_lines = []
        self.output_state = "OUTPUT_CONNECTING"
        self.proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, bufsize=0)
        self.pid = self.proc.pid
        self.started_at = datetime.now(timezone.utc)
        args = " ".join(a if a not in self._secrets and all(s not in a for s in self._secrets if s) else "••••" for a in argv[1:])
        self.on_log("system", f"ffmpeg started pid={self.pid} args={scrub(args, *self._secrets)}")
        self._t = threading.Thread(target=self._reader, daemon=True); self._t.start()
        return self.pid

    def _handle_line(self, line: str):
        if not line: return
        self.last_lines.append(scrub(line[-500:], *self._secrets))
        self.last_lines = self.last_lines[-30:]
        st = parse_ffmpeg_stats(line)
        if st:
            from datetime import datetime, timezone as _tz
            self.last_stats_at = datetime.now(_tz.utc)
            self.frames_seen = st["frames"]
            if st["frames"] > 0 and st["bitrate_kbps"] > 0:
                self.output_state = "OUTPUT_ACTIVE"
            self.on_metrics(st)

    def _reader(self):
        # Real FFmpeg progress uses '\r' separators (final '\n'); read raw chunks and split on both (audit C5).
        rc = None
        buf = b""
        try:
            fd = self.proc.stderr.fileno()
            while True:
                chunk = os.read(fd, 4096)
                if not chunk: break
                buf += chunk
                while b"\n" in buf or b"\r" in buf:
                    idx_n, idx_r = buf.find(b"\n"), buf.find(b"\r")
                    idx = min([i for i in (idx_n, idx_r) if i >= 0])
                    raw, buf = buf[:idx], buf[idx + 1:]
                    if raw.strip():
                        self._handle_line(raw.decode("utf-8", "replace"))
            if buf.strip():
                self._handle_line(buf.decode("utf-8", "replace"))
        except Exception:
            pass
        self.output_state = "OUTPUT_FAILED" if not self._stopping.is_set() else self.output_state
        try: rc = self.proc.wait(timeout=5)
        except Exception:
            try: self.proc.kill()
            except Exception: pass
            rc = self.proc.poll()
        if not self._stopping.is_set():
            self.on_exit(rc if rc is not None else -1, list(self.last_lines))

    @property
    def alive(self): return self.proc is not None and self.proc.poll() is None

    def stop(self, timeout=8):
        self._stopping.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()  # SIGTERM — graceful
            try: self.proc.wait(timeout=timeout)
            except Exception:
                self.proc.kill()
        if self._t: self._t.join(timeout=3)
