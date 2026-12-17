"""Measured FFmpeg capacity benchmark (Phase 9 §8).

Runs N real FFmpeg encodes (lavfi testsrc2 -> null muxer, libx264 veryfast) at a
profile's resolution simultaneously, samples process-tree CPU/RAM while they run,
and records actual bitrate / frames / dropped frames from FFmpeg's own stats.
Nothing here assumes capacity — results feed PROFILE_RESOURCES recalibration.

CPU sampling without psutil: on Linux read /proc/<pid>/stat utime+stime deltas;
elsewhere fall back to wall-clock process times via `resource` (unix) or 0 with a
note. RAM: /proc/<pid>/status VmRSS summed (Linux), else 0 with a note.
"""
import os, re, subprocess, sys, tempfile, time, shutil, socket, threading
from ..core.config import PROFILES, settings

def _ffmpeg_bin() -> str:
    if settings.fake_ffmpeg:
        raise RuntimeError("benchmark requires a real FFmpeg (STREAMVAULT_FAKE_FFMPEG=1 set)")
    p = shutil.which(settings.ffmpeg_bin)
    if p: return p
    if os.path.exists(settings.ffmpeg_bin): return settings.ffmpeg_bin
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return ""

def _proc_cpu_seconds(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/stat") as f: parts = f.read().split()
        ticks = os.sysconf("SC_CLK_TCK")
        return (int(parts[13]) + int(parts[14])) / ticks
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            class FT(ctypes.Structure): _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_INFORMATION
            if not h: return 0.0
            try:
                cr, ex, kr, us = FT(), FT(), FT(), FT()
                if k32.GetProcessTimes(h, ctypes.byref(cr), ctypes.byref(ex), ctypes.byref(kr), ctypes.byref(us)):
                    return ((kr.hi << 32 | kr.lo) + (us.hi << 32 | us.lo)) / 1e7
            finally: k32.CloseHandle(h)
        except Exception:
            pass
    return 0.0

def _proc_rss_kb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"): return float(line.split()[1])
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            class PMC(ctypes.Structure):
                _fields_ = [("cb", ctypes.c_ulong), ("pf", ctypes.c_ulong), ("peak", ctypes.c_size_t), ("ws", ctypes.c_size_t)] + \
                           [("x", ctypes.c_size_t)] * 6
            k32 = ctypes.windll.kernel32; psapi = ctypes.windll.psapi
            h = k32.OpenProcess(0x1000 | 0x10, False, pid)
            if not h: return 0.0
            try:
                m = PMC(); m.cb = ctypes.sizeof(PMC)
                if psapi.GetProcessMemoryInfo(h, ctypes.byref(m), ctypes.sizeof(PMC)):
                    return m.ws / 1024
            finally: k32.CloseHandle(h)
        except Exception:
            pass
    return 0.0

STATS_RE = re.compile(r"frame=\s*(\d+).*?fps=\s*([\d.]+).*?bitrate=\s*([\d.]+)\s*kbits/s(?:.*?drop=\s*(\d+))?")

def run_benchmark(*, profile: str = "720p", streams: int = 1, seconds: float = 20,
                  ffmpeg_bin: str = "", encoder: str = "libx264") -> dict:
    ff = ffmpeg_bin or _ffmpeg_bin()
    if not ff or not os.path.exists(ff) and not shutil.which(ff):
        raise RuntimeError("no real ffmpeg binary found (PATH or imageio-ffmpeg)")
    prof = PROFILES.get(profile)
    if not prof: raise ValueError(f"unknown profile {profile}; known: {sorted(PROFILES)}")
    if streams < 1 or streams > 8: raise ValueError("streams must be 1..8")
    seconds = max(3.0, min(180.0, float(seconds)))
    procs, outputs = [], []
    results = {"frames": 0, "dropped_frames": 0, "bitrates": []}
    def reader(proc, buf, idx):
        assert outputs[idx] is not None
        fd = proc.stderr.fileno(); data = b""
        while True:
            try: chunk = os.read(fd, 8192)
            except Exception: break
            if not chunk: break
            data += chunk
            while b"\n" in data or b"\r" in data:
                i = min([j for j in (data.find(b"\n"), data.find(b"\r")) if j >= 0])
                raw, data = data[:i], data[i+1:]
                m = STATS_RE.search(raw.decode("utf-8", "replace"))
                if m:
                    st = {"frames": int(m.group(1)), "fps": float(m.group(2)),
                          "bitrate_kbps": float(m.group(3)), "dropped": int(m.group(4) or 0)}
                    buf["last"] = st
    threads = []  # noqa
    outdir = tempfile.mkdtemp(prefix="sv-bench-")
    try:
        for i in range(streams):
            vf = f"scale={prof['width']}:{prof['height']},fps={prof['fps']},format=yuv420p"
            # FLV file output (not null): the null muxer reports bitrate=N/A, which
            # would make the measured network/bitrate numbers meaningless.
            argv = [ff, "-hide_banner", "-loglevel", "info", "-stats_period", "1", "-re",
                    "-f", "lavfi", "-i", f"testsrc2=size={prof['width']}x{prof['height']}:rate={prof['fps']}",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=100000",
                    "-vf", vf, "-t", str(seconds), "-c:v", encoder, "-preset", "veryfast",
                    "-b:v", f"{prof['video_kbps']}k", "-maxrate", f"{prof['video_kbps']}k",
                    "-c:a", "aac", "-b:a", f"{prof['audio_kbps']}k",
                    "-f", "flv", os.path.join(outdir, f"bench{i}.flv")]
            p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, bufsize=0)
            procs.append(p); outputs.append({})
            t = threading.Thread(target=reader, args=(p, outputs[-1], i), daemon=True)
            t.start(); threads.append(t)
        cpu0 = {p.pid: _proc_cpu_seconds(p.pid) for p in procs}
        rss_peak = 0.0
        t0 = time.time()
        while time.time() - t0 < seconds:
            alive = [p for p in procs if p.poll() is None]
            if not alive: break
            rss_peak = max(rss_peak, sum(_proc_rss_kb(p.pid) for p in alive))
            time.sleep(0.5)
        elapsed = time.time() - t0
        for p in procs:
            try: p.wait(timeout=10)
            except Exception:
                try: p.kill()
                except Exception: pass
        for t in threads: t.join(timeout=3)
    finally:
        for p in procs:
            if p.poll() is None:
                try: p.kill()
                except Exception: pass
        try:
            for f in os.listdir(outdir): os.remove(os.path.join(outdir, f))
            os.rmdir(outdir)
        except Exception: pass
    for o in outputs:
        last = o.get("last") or {}
        results["frames"] += last.get("frames", 0)
        results["dropped_frames"] += last.get("dropped", 0)
        if last.get("bitrate_kbps"): results["bitrates"].append(last["bitrate_kbps"])
    cpu1 = {p.pid: _proc_cpu_seconds(p.pid) for p in procs}
    cpu_seconds = sum(max(0.0, cpu1.get(pid, 0) - cpu0.get(pid, 0)) for pid in cpu0)
    cores = os.cpu_count() or 1
    cpu_pct_of_host = round(cpu_seconds / max(0.1, elapsed) / cores * 100, 2)
    avg_bitrate = round(sum(results["bitrates"]) / len(results["bitrates"]), 1) if results["bitrates"] else 0.0
    notes = (f"real ffmpeg lavfi testsrc2 {prof['width']}x{prof['height']}@{prof['fps']} libx264/veryfast "
             f"x{streams}, {elapsed:.1f}s wall; cpu_seconds={cpu_seconds:.2f} across {cores} cores; "
             f"per-stream cores={cpu_seconds/max(0.1,elapsed)/streams:.2f}; "
             + ("RSS sampled from /proc" if rss_peak else "RSS/CPU sampling unavailable on this OS (values 0 — rerun on Linux for per-process CPU/RAM)"))
    return {"profile": profile, "streams_count": streams, "cpu_pct": cpu_pct_of_host,
            "ram_mb": round(rss_peak / 1024, 1), "avg_bitrate_kbps": avg_bitrate,
            "network_out_mbps": round(avg_bitrate * streams / 1000, 3),
            "dropped_frames": results["dropped_frames"], "frames": results["frames"],
            "duration_seconds": round(elapsed, 1), "host": f"{socket.gethostname()} ({cores} cores)",
            "notes": notes}

if __name__ == "__main__":
    import argparse, json
    ap = argparse.ArgumentParser(description="STREAMVAULT FFmpeg capacity benchmark (real encodes)")
    ap.add_argument("--profile", default="720p"); ap.add_argument("--streams", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=20); ap.add_argument("--save", action="store_true",
                    help="also persist a BenchmarkResult row (needs DB configured)")
    a = ap.parse_args()
    res = run_benchmark(profile=a.profile, streams=a.streams, seconds=a.seconds)
    print(json.dumps(res, indent=2))
    if a.save:
        from ..core.database import SessionLocal, init_db
        from ..models import BenchmarkResult
        init_db(); db = SessionLocal()
        db.add(BenchmarkResult(**res)); db.commit(); print("saved BenchmarkResult row")
