# Altare Cloud — single-container STREAMVAULT image (no Altare SDK).
# One container = FastAPI control plane + standalone FFmpeg worker + scheduler.
# Persistent state lives only on the mounted volume at /data.
FROM python:3.12.7-slim-bookworm AS builder
WORKDIR /build
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir --upgrade pip
COPY backend/requirements.txt ./requirements.txt
RUN /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

FROM python:3.12.7-slim-bookworm AS runtime
# Real FFmpeg/FFprobe bundled in-image (requirement #4). Build-time assertions
# fail the image if encoders/protocols expected for YouTube RTMPS are missing.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && ffmpeg -version | head -1 \
 && ffprobe -version | head -1 \
 && ffmpeg -hide_banner -encoders 2>/dev/null | grep -E " libx264| aac " \
 && ffmpeg -hide_banner -protocols 2>/dev/null | grep -E "^\s+rtmps$" \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10002 --create-home --shell /bin/bash appuser
COPY --from=builder /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    STREAMVAULT_PROFILE=altare-cloud \
    STREAMVAULT_ENV=production \
    STREAMVAULT_FAKE_FFMPEG=0 \
    STREAMVAULT_EMBEDDED_WORKER=0 \
    STREAMVAULT_FFMPEG_BIN=ffmpeg \
    STREAMVAULT_FFPROBE_BIN=ffprobe \
    STREAMVAULT_DATABASE_URL=sqlite:////data/streamvault.db \
    STREAMVAULT_LOCAL_STORAGE_DIR=/data/media \
    STREAMVAULT_BACKUP_DIR=/data/backups \
    STREAMVAULT_MAX_CONCURRENT_STREAMS=1 \
    STREAMVAULT_CAPACITY_HEADROOM=0.8 \
    STREAMVAULT_STALL_SECONDS=45 \
    STREAMVAULT_MAX_RESTARTS_PER_HOUR=10 \
    STREAMVAULT_API_PORT=8000 \
    PORT=8000
WORKDIR /app
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./alembic.ini
COPY infrastructure/altare/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
RUN mkdir -p /data/media /data/backups && chown -R appuser:appuser /app /data
VOLUME ["/data"]
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=15s \
  CMD ["sh", "-c", "curl -fsS http://127.0.0.1:${PORT:-8000}/health || exit 1"]
ENTRYPOINT ["/entrypoint.sh"]
