"""ffprobe wrapper. Graceful when ffprobe is absent (cloud worker image always has it)."""
import json, subprocess, shutil
from ..core.config import settings

def probe_media(path: str):
    """Returns dict(duration,width,height,video_codec,audio_codec) or raises ValueError with reason."""
    if settings.fake_ffmpeg:
        return {"duration": 0, "width": None, "height": None, "video_codec": "", "audio_codec": "", "probe_skipped": True}
    ffprobe = settings.ffprobe_bin
    if not shutil.which(ffprobe):
        # Local machines without ffmpeg: accept file, mark dimensions unknown. Worker image probes for real.
        return {"duration": None, "width": None, "height": None, "video_codec": "", "audio_codec": "", "probe_skipped": True, "probe_error": "ffprobe not available"}
    argv = [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise ValueError(f"ffprobe failed: {(p.stderr or '')[:300]}")
    data = json.loads(p.stdout or "{}")
    fmt = data.get("format", {})
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    return {"duration": float(fmt.get("duration") or 0) or None, "width": v.get("width"), "height": v.get("height"),
            "video_codec": v.get("codec_name", ""), "audio_codec": a.get("codec_name", ""), "probe_skipped": False}

def ffmpeg_available() -> bool:
    if settings.fake_ffmpeg: return True
    return shutil.which(settings.ffmpeg_bin) is not None

def ffmpeg_version() -> str:
    if settings.fake_ffmpeg: return "fake-ffmpeg-stub (STREAMVAULT_FAKE_FFMPEG=1)"
    try:
        p = subprocess.run([settings.ffmpeg_bin, "-version"], capture_output=True, text=True, timeout=10)
        return (p.stdout or p.stderr).splitlines()[0] if (p.stdout or p.stderr) else "unavailable"
    except Exception as e:
        return f"unavailable: {e}"
