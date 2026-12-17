"""REAL FFmpeg validation (Phase 9D). Skipped only if no ffmpeg binary can be found.
Uses imageio-ffmpeg's bundled binary when ffmpeg is not on PATH — still a genuine
FFmpeg 9.x (libx264/aac/rtmps verified), not our stub."""
import os, shutil, subprocess, sys, time, pytest

def _ffmpeg_bin():
    p = shutil.which("ffmpeg")
    if p: return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None

FF = _ffmpeg_bin()

@pytest.mark.skipif(not FF, reason="no real ffmpeg binary available (install ffmpeg or imageio-ffmpeg)")
def test_real_ffmpeg_capabilities():
    ver = subprocess.run([FF, "-version"], capture_output=True, text=True).stdout
    assert "ffmpeg version" in ver
    _e = subprocess.run([FF, "-hide_banner", "-encoders"], capture_output=True, text=True)
    enc = (_e.stdout or "") + (_e.stderr or "")
    assert "libx264" in enc and "aac" in enc
    _p = subprocess.run([FF, "-hide_banner", "-protocols"], capture_output=True, text=True)
    proto = (_p.stdout or "") + (_p.stderr or "")
    assert "rtmps" in proto

@pytest.mark.skipif(not FF, reason="no real ffmpeg binary available (install ffmpeg or imageio-ffmpeg)")
def test_real_playlist_encode_loop(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "fake_ffmpeg", False)
    monkeypatch.setattr(settings, "ffmpeg_bin", FF)
    # generate two real clips (video+audio) programmatically
    clips = []
    for i in range(2):
        out = tmp_path / f"clip{i}.mp4"; clips.append(str(out))
        r = subprocess.run([FF, "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=3",
                            "-f", "lavfi", "-i", f"sine=frequency={440+i*110}:duration=3",
                            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out)],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr[-500:]
        assert os.path.getsize(str(out)) > 10000
    # ffprobe-equivalent validation via ffmpeg -i (imageio ships no ffprobe)
    probe = subprocess.run([FF, "-i", clips[0]], capture_output=True, text=True)
    assert "Video: h264" in probe.stderr and "Audio: aac" in probe.stderr

    # encode playlist-loop via the PRODUCTION argv builder to a local FLV (RTMP-family container)
    from app.streaming.worker import build_ffmpeg_argv, FFmpegWorker
    dest = str(tmp_path / "out.flv")
    argv, concat = build_ffmpeg_argv(source_kind="playlist", media_paths=clips, live_input_url="",
                                     dest_url=dest, width=320, height=240, fps=30, video_kbps=800,
                                     audio_kbps=96, encoder="libx264", tmpdir=str(tmp_path), loop=True)
    assert argv[0] == FF and "-stream_loop" in argv and "-f" in argv
    metrics, exited = [], {}
    w = FFmpegWorker("real-ffmpeg-test", lambda st: metrics.append(st),
                     lambda rc, lines: exited.update(rc=rc), lambda l, m: None)
    w.start(argv)
    deadline = time.time() + 20
    while time.time() < deadline and not (metrics and metrics[-1]["frames"] >= 180 and metrics[-1]["bitrate_kbps"] > 0):
        time.sleep(0.25)
    state = w.output_state
    w.stop()
    assert metrics, "no stats parsed from real ffmpeg"
    assert metrics[-1]["frames"] > 0 and metrics[-1]["bitrate_kbps"] > 0
    assert state == "OUTPUT_ACTIVE"
    time.sleep(0.5)
    assert os.path.getsize(dest) > 10000, "encoded FLV output must be non-trivial"
