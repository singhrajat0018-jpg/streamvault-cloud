"""Local source bridge: captures camera/mic/screen on THIS pc and pushes to the
cloud input gateway + heartbeats the control plane. Honest constraint: it can
only run while this computer is on — pre-recorded mode is the PC-off path.

Usage:
  python -m bridge --api https://your-cloud --input-id <uuid> --token <bridge-token> --kind camera
  python -m bridge --api http://127.0.0.1:8000 --input-id <uuid> --token <t> --kind screen --push rtmp://gateway/live/key
Requires ffmpeg on PATH (dshow on Windows / avfoundation on macOS / v4l2+x11grab on Linux).
"""
import argparse, subprocess, sys, threading, time, json, urllib.request

def list_devices(kind):
    if sys.platform.startswith("win"):
        p = subprocess.run(["ffmpeg", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                           capture_output=True, text=True)
        print(p.stderr)
    else:
        print("Use `ffmpeg -f avfoundation -list_devices true -i \"\"` (macOS) or `v4l2-ctl --list-devices` (Linux).")

def capture_argv(kind, push_url, device):
    if sys.platform.startswith("win"):
        src = {"camera": "video=Integrated Camera", "microphone": "audio=Microphone",
               "screen": "video=screen-capture-recorder"}.get(kind, "video=Integrated Camera")
        if device: src = device
        return ["ffmpeg", "-f", "dshow", "-i", src, "-c:v", "libx264", "-preset", "veryfast",
                "-b:v", "3500k", "-c:a", "aac", "-b:a", "160k", "-f", "flv", push_url]
    if sys.platform == "darwin":
        src = {"camera": "0:none", "screen": "1:none", "microphone": "none:0"}.get(kind, "0:none")
        return ["ffmpeg", "-f", "avfoundation", "-i", src, "-c:v", "libx264", "-preset", "veryfast",
                "-b:v", "3500k", "-c:a", "aac", "-b:a", "160k", "-f", "flv", push_url]
    src = {"camera": "/dev/video0", "screen": ":0.0"}.get(kind, "/dev/video0")
    grab = "x11grab" if kind == "screen" else "v4l2"
    return ["ffmpeg", "-f", grab, "-i", src, "-c:v", "libx264", "-preset", "veryfast",
            "-b:v", "3500k", "-c:a", "aac", "-b:a", "160k", "-f", "flv", push_url]

def heartbeat(api_base, input_id, token, quality):
    body = json.dumps({"quality": quality, "status": "connected"}).encode()
    req = urllib.request.Request(f"{api_base.rstrip('/')}/inputs/{input_id}/heartbeat",
                                 data=body, headers={"Content-Type": "application/json", "X-Bridge-Token": token}, method="POST")
    urllib.request.urlopen(req, timeout=10).read()

def main():
    ap = argparse.ArgumentParser(description="StreamVault local source bridge")
    ap.add_argument("--api", required=True, help="cloud API base URL")
    ap.add_argument("--input-id", required=True)
    ap.add_argument("--token", required=True, help="bridge token (shown once at input creation)")
    ap.add_argument("--kind", default="camera", choices=["camera", "microphone", "screen"])
    ap.add_argument("--push", default="", help="cloud input-gateway RTMP URL; defaults to rtmp://<api-host>:1935/live/<input-id>")
    ap.add_argument("--device", default="")
    ap.add_argument("--list-devices", action="store_true")
    args = ap.parse_args()
    if args.list_devices:
        list_devices(args.kind); return
    push = args.push or f"rtmp://{args.api.split('//')[-1].split(':')[0].split('/')[0]}:1935/live/{args.input_id}"
    stop = threading.Event()
    def beat():
        while not stop.is_set():
            try: heartbeat(args.api, args.input_id, args.token, f"{args.kind} via bridge")
            except Exception as e: print(f"[bridge] heartbeat failed: {e}", file=sys.stderr)
            stop.wait(10)
    threading.Thread(target=beat, daemon=True).start()
    print(f"[bridge] capturing {args.kind} -> {push} (Ctrl-C to stop). This only runs while this PC is on.")
    proc = subprocess.Popen(capture_argv(args.kind, push, args.device))
    try: proc.wait()
    finally: stop.set()

if __name__ == "__main__":
    main()
