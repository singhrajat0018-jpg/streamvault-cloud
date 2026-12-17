#!/usr/bin/env bash
# Cloud provisioning checks for a persistent host (Hetzner CPX / dedicated vCPU recommended).
# Verifies the things a broken deploy usually misses BEFORE you trust it with a broadcast.
set -euo pipefail
echo "== ffmpeg (in worker image) =="
docker run --rm streamvault-worker ffmpeg -version | head -1 || { echo "FAIL: build infrastructure/docker/Dockerfile.worker first"; exit 1; }
echo "== compose up =="
docker compose up -d --build
echo "== health =="
sleep 5
curl -fsS http://127.0.0.1:${API_PORT:-8000}/health
curl -fsS http://127.0.0.1:${API_PORT:-8000}/health/ffmpeg
echo "== RTMPS reachability (YouTube ingest) =="
timeout 5 bash -c 'cat < /dev/null > /dev/tcp/a.rtmp.youtube.com/443' && echo "OK: TCP 443 to YouTube ingest reachable" || echo "WARN: check egress firewall for RTMPS"
echo "Provisioning checks done. Set real secrets in .env (never placeholders) and put TLS certs in the certs volume."
