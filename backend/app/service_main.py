"""Windows service entry point (Phase 3).

Modes:
  python -m app.service_main            → SCM dispatch (via pywin32 HandleCommandLine)
  python -m app.service_main --console  → run the same core in the foreground (dev/tests)
  python service_main.py install|start|stop|...   → pywin32util commands (NOT the
      supported installer path — use infrastructure/windows/install-service.ps1,
      which sets the virtual service account, registry environment, delayed-auto
      start and recovery actions that bare pywin32 install does not.)

Before any app.* import, _apply_service_config() reads
<data-root>\\config\\service.json (written by the installer/bootstrap) and
injects environment defaults, because core.config.Settings is a singleton
built at import time. The SCM process environment (registry
Services\\StreamVault\\Environment) takes precedence for values the
installer sets there.
"""
import json, os, sys

def _apply_service_config() -> dict:
    root = os.environ.get("STREAMVAULT_DATA_ROOT", "").strip() or os.path.join(
        os.environ.get("ProgramData", r"C:\ProgramData"), "StreamVault")
    cfg = {}
    try:
        with open(os.path.join(root, "config", "service.json"), encoding="utf-8") as f:
            cfg = json.load(f) or {}
    except Exception:
        cfg = {}
    mapping = {"data_root": "STREAMVAULT_DATA_ROOT", "ffmpeg_bin": "STREAMVAULT_FFMPEG_BIN",
               "ffprobe_bin": "STREAMVAULT_FFPROBE_BIN", "tools_dir": "STREAMVAULT_TOOLS_DIR",
               "api_port": "STREAMVAULT_API_PORT"}
    for k, envk in mapping.items():
        if cfg.get(k) and not os.environ.get(envk):
            os.environ[envk] = str(cfg[k])
    os.environ.setdefault("STREAMVAULT_DATA_ROOT", root)
    os.environ.setdefault("STREAMVAULT_PROFILE", "local-pc")
    # ensure the backend package is importable regardless of SCM cwd (System32)
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if backend not in sys.path: sys.path.insert(0, backend)
    return cfg

if __name__ == "__main__":
    _cfg = _apply_service_config()
    if "--console" in sys.argv:
        from app.service_core import StreamVaultServiceCore
        port = int(_cfg.get("api_port") or os.environ.get("STREAMVAULT_API_PORT", "8000") or 8000)
        print(f"[streamvault-service] console mode api=127.0.0.1:{port}", flush=True)
        StreamVaultServiceCore(api_port=port).run_blocking()
    else:
        import win32serviceutil, win32service, servicemanager

        class StreamVaultService(win32serviceutil.ServiceFramework):
            _svc_name_ = "StreamVault"
            _svc_display_name_ = "StreamVault Streaming Service"
            _svc_description_ = "STREAMVAULT local streaming service: owns FFmpeg workers, scheduler and loopback API. The desktop is control-only."
            _svc_deps_ = []

            def __init__(self, args):
                win32serviceutil.ServiceFramework.__init__(self, args)
                self._core = None

            def SvcStop(self):
                self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
                self._log("info", "StreamVault: stop requested by SCM")
                if self._core: self._core.request_stop()

            def SvcShutdown(self):
                self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
                self._log("info", "StreamVault: shutdown requested by SCM/OS")
                if self._core: self._core.request_stop()

            def _log(self, level, msg):
                try:
                    if level == "info": servicemanager.LogInfoEvent(msg)
                    elif level == "error": servicemanager.LogErrorMsg(msg)
                    elif level == "warning": servicemanager.LogWarningMsg(msg)
                except Exception:
                    pass  # event source may be unregistered; never kill the service over logging

            def SvcDoRun(self):
                self._log("info", "StreamVault: starting")
                self.ReportServiceStatus(win32service.SERVICE_START_PENDING, waitHint=120000)
                try:
                    from app.service_core import StreamVaultServiceCore
                    port = int(_cfg.get("api_port") or os.environ.get("STREAMVAULT_API_PORT", "8000") or 8000)
                    self._core = StreamVaultServiceCore(api_port=port)
                    st = self._core.start()
                    self.ReportServiceStatus(win32service.SERVICE_RUNNING)
                    self._log("info", "StreamVault: RUNNING status=%s" % (st or {}))
                    try:
                        self._core.wait_for_stop()
                    finally:
                        self._core.stop()
                        self._log("info", "StreamVault: stopped")
                except Exception as exc:
                    import traceback
                    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-2000:]
                    self._log("error", "StreamVault service start failed: %r" % exc)
                    self._log("error", "Stack: %s" % tb)
                    try:
                        from app.core.paths import LocalPaths
                        os.makedirs(LocalPaths().p("runtime"), exist_ok=True)
                        with open(LocalPaths().p("runtime", "service-crash.log"), "a", encoding="utf-8") as f:
                            f.write("SvcDoRun failed: %r\n%s\n" % (exc, tb))
                    except Exception:
                        pass
                    self.ReportServiceStatus(win32service.SERVICE_STOPPED, win32service.SERVICE_NONCRITICAL_ERROR, 0)
                    raise

        # pywin32 >= 306: HandleCommandLine with no args only prints usage.
        # When SCM launches `pythonw -m app.service_main` (no args) we must
        # enter the dispatcher ourselves (verified against installed source).
        if len(sys.argv) <= 1:
            try:
                servicemanager.PrepareToHostSingle(StreamVaultService)
                servicemanager.Initialize(StreamVaultService._svc_name_, StreamVaultService._svc_display_name_)
                servicemanager.StartServiceCtrlDispatcher()
            except servicemanager.startup_error as e:
                print(f"StreamVault service dispatcher failed: {e}", file=sys.stderr)
                raise
        else:
            win32serviceutil.HandleCommandLine(StreamVaultService)
