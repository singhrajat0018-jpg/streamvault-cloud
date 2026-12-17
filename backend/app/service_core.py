"""StreamVault service core (Phase 3) — transport-agnostic heart of the
Windows service. The pywin32 wrapper (app/service_main.py) and the console
runner both drive this class; tests drive it without SCM.

Ownership model: THIS core (one process) owns the singleton Supervisor
(FFmpeg children), the scheduler thread, and the uvicorn API thread bound
to 127.0.0.1 only. Electron/dx never owns workers.
"""
import json, logging, os, threading, time

log = logging.getLogger("streamvault.service")

class StreamVaultServiceCore:
    def __init__(self, api_port: int | None = None):
        self.api_port = int(api_port or os.environ.get("STREAMVAULT_API_PORT", "8000") or 8000)
        self.api_host = "127.0.0.1"  # loopback ONLY — never 0.0.0.0 in the service
        self._stop_event = threading.Event()
        self._stopped = threading.Event()
        self._server = None
        self._threads = []
        self.started_at = None

    # ------------------------------------------------------------- status file
    def _status_file(self) -> str:
        from .core.paths import LocalPaths
        return LocalPaths().p("runtime", "service-status.json")

    def _write_status(self, state: str, **kw):
        from .core.service_status import set_status
        st = set_status(state, api=f"{self.api_host}:{self.api_port}", mode=kw.pop("mode", "windows-service"), **kw)
        try:
            path = self._status_file()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f: json.dump(st, f, indent=2)
            os.replace(tmp, path)
        except Exception:
            pass
        return st

    # ------------------------------------------------------------- lifecycle
    def start(self) -> dict:
        os.environ.setdefault("STREAMVAULT_PROFILE", "local-pc")
        os.environ.setdefault("STREAMVAULT_EMBEDDED_WORKER", "0")  # core owns supervisor/scheduler; lifespan stays out
        from .core.local_runtime import init_local_runtime
        from .core.paths import LocalPaths
        from .core.database import init_db
        paths = LocalPaths()
        def _crash(msg):
            try:
                os.makedirs(paths.p("runtime"), exist_ok=True)
                with open(paths.p("runtime", "service-crash.log"), "a", encoding="utf-8") as f:
                    f.write(msg + "\n")
            except Exception:
                pass
        try:
            info = init_local_runtime()
        except Exception as e:
            _crash("init_local_runtime failed: %r" % e)
            raise
        try:
            os.makedirs(paths.logs_dir, exist_ok=True)
            fh = logging.FileHandler(os.path.join(paths.logs_dir, "service.log"), encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
            logging.getLogger().addHandler(fh)
        except Exception:
            pass
        try:
            init_db(backups_dir=paths.backups_dir)
        except Exception as e:
            _crash("init_db failed: %r" % e)
            raise
        self._write_status("STARTING", profile=info.get("profile"))
        _crash("stage: after_starting")

        from .services.supervisor import supervisor
        supervisor.start_background()  # reconcile() runs first inside run_forever
        self._threads.append(supervisor._thread)
        _crash("stage: supervisor_started")

        def _scheduler_loop():
            from .core.database import SessionLocal
            from .services.scheduler import run_due_schedules
            from .services.events import record_event
            while not self._stop_event.is_set():
                db = SessionLocal()
                try: run_due_schedules(db, supervisor, record_event)
                except Exception: db.rollback()
                finally: db.close()
                self._stop_event.wait(15)
        t = threading.Thread(target=_scheduler_loop, daemon=True, name="sv-scheduler")
        t.start(); self._threads.append(t)
        _crash("stage: scheduler_started")

        try:
            import uvicorn
            from .main import app
            config = uvicorn.Config(app, host=self.api_host, port=self.api_port, log_level="warning")
            self._server = uvicorn.Server(config)
            t2 = threading.Thread(target=self._server.run, daemon=True, name="sv-api")
            t2.start(); self._threads.append(t2)
            for _ in range(100):
                if getattr(self._server, "started", False): break
                if self._stop_event.is_set(): break
                time.sleep(0.1)
            _crash("stage: api_wait_done")
            self.started_at = time.time()
            st = self._write_status("RUNNING", profile=info.get("profile"), host=self.api_host, port=self.api_port)
            log.info("StreamVault service RUNNING api=%s:%s profile=%s", self.api_host, self.api_port, info.get("profile"))
            return st
        except Exception as e:
            import traceback
            _crash("start failed: %r\n%s" % (e, "".join(traceback.format_exception(type(e), e, e.__traceback__))))
            raise

    def wait_for_stop(self):
        self._stop_event.wait()

    def request_stop(self):
        """SCM stop/shutdown entry (SvcDoRun thread notices and calls stop())."""
        self._stop_event.set()

    def stop(self, timeout: float = 20.0) -> dict:
        if self._stopped.is_set(): return {"state": "STOPPED"}
        self._write_status("STOPPING")
        self._stop_event.set()
        try:
            from .services.supervisor import supervisor
            supervisor._stop.set()
            for w in list(supervisor.workers.values()):
                try: w.stop()
                except Exception: pass
        except Exception:
            pass
        if self._server is not None:
            self._server.should_exit = True
        deadline = time.time() + timeout
        for t in list(self._threads):
            remaining = max(0.1, deadline - time.time())
            try: t.join(timeout=remaining)
            except Exception: pass
        st = self._write_status("STOPPED")
        self._stopped.set()
        log.info("StreamVault service STOPPED")
        return st

    def run_blocking(self) -> dict:
        st = self.start()
        try: self.wait_for_stop()
        except KeyboardInterrupt: pass
        return self.stop() if not self._stopped.is_set() else st
