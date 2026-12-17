#!/bin/sh
# Generate a self-signed cert ONLY if none is mounted (production: mount real certs, e.g. certbot).
set -e
if [ ! -f /etc/nginx/certs/fullchain.pem ]; then
  echo "[proxy] no certificate found — generating SELF-SIGNED cert for local/dev use. Mount real certs in production."
  openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
    -keyout /etc/nginx/certs/privkey.pem -out /etc/nginx/certs/fullchain.pem \
    -subj "/CN=localhost" 2>/dev/null
fi
exec nginx -g "daemon off;"
