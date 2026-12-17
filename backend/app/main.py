import os, threading, time
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .core.config import settings, validate_for_production
validate_for_production()  # fail fast in production (audit C1/C2)
from .core.database import init_db, SessionLocal
from .api.routes import router
from .services.supervisor import supervisor
from .services.scheduler import run_due_schedules
from .services.events import record_event

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cache-Control", "no-store")
        if request.url.scheme == "https":
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp

class RateLimitMiddleware(BaseHTTPMiddleware):
    _hits = {}
    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/auth/"):
            ip = request.client.host if request.client else "x"
            now = time.time()
            hits = [t for t in self._hits.get(ip, []) if now - t < 60]
            hits.append(now); self._hits[ip] = hits
            if len(hits) > 60:
                return JSONResponse({"detail": "rate limit exceeded"}, status_code=429)
        return await call_next(request)

_scheduler_started = False
def _scheduler_loop():
    global _scheduler_started
    if _scheduler_started: return
    _scheduler_started = True
    def run():
        while True:
            db = SessionLocal()
            try: run_due_schedules(db, supervisor, record_event)
            except Exception: db.rollback()
            finally: db.close()
            time.sleep(15)
    threading.Thread(target=run, daemon=True).start()

@asynccontextmanager
async def lifespan(app):
    from .core.local_runtime import init_local_runtime
    from .core.paths import LocalPaths
    _info = init_local_runtime()
    skip_migrations = os.environ.get("STREAMVAULT_SKIP_MIGRATIONS") == "1"
    init_db(backups_dir=LocalPaths().backups_dir if _info.get("local") else "",
            skip_migrations=skip_migrations)
    if os.environ.get("STREAMVAULT_EMBEDDED_WORKER", "1") == "1":
        # Local/dev single-host mode: control plane also hosts workers.
        # Production: set 0 on the API and run worker_main separately (docker-compose).
        supervisor.start_background()   # reconcile() runs first inside run_forever
        _scheduler_loop()
    elif settings.env == "production":
        # Pure control plane: place streams onto registered worker servers, never spawn here.
        supervisor.register_self = False
    yield

app = FastAPI(title="STREAMVAULT CLOUD API", version="1.0.0", lifespan=lifespan)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(router)

@app.exception_handler(Exception)
async def unhandled(request, exc):
    return JSONResponse(status_code=500, content={"detail": "internal server error", "code": "internal"})
