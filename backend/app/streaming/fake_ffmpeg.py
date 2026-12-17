"""Dev/test FFmpeg stub: emits real-format stats lines to stderr so the full
worker lifecycle (LIVE detection, metrics, restart) is exercised without a binary.
Enabled ONLY via STREAMVAULT_FAKE_FFMPEG=1. Never used in production."""
import sys, time, signal

def main():
    stop = {"v": False}
    def _sig(*a): stop["v"] = True
    signal.signal(signal.SIGTERM, _sig)
    try: signal.signal(signal.SIGINT, _sig)
    except Exception: pass
    # last argv is the output URL; never print it (may contain stream key)
    frame = 0
    start = time.time()
    try:
        while not stop["v"]:
            frame += 30
            elapsed = time.time() - start
            print(f"frame={frame} fps=30.0 q=28.0 size=1024kB time=00:00:{elapsed:05.1f} bitrate=6000.0kbits/s speed=1.0x", file=sys.stderr, flush=True)
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    print("Exiting normally, received signal 15.", file=sys.stderr, flush=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
