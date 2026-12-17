# PHASE 9J — Security Audit

Scope: JWT, password hashing, Fernet encryption, key management, HTTPS, cookies, WebSocket auth, CORS, rate limits, upload validation, path traversal, command/SQL injection, Redis/Postgres exposure, Docker permissions, SSH handling, firewall, rotation, backups. Method: code inspection + executed tests. Date basis: Phase 9 implementation.

## Verdict summary
Fixed in Phase 9: production fail-fast secrets validation (C1), fake-mode rejection in production (C2), CORS wildcard rejection in production, security-headers middleware (nosniff/DENY/no-referrer/no-store/HSTS on https), streamed uploads with size enforcement during spool, non-root images, `no-new-privileges`, Redis password + healthchecks, API bound to loopback (proxy is the public entry), DB/Redis passwords required via env (no defaults), scheduler no longer owns publishers.

## Control-by-control
| Area | State | Evidence / residual risk |
|---|---|---|
| Passwords | PBKDF2-HMAC-SHA256 600k, per-user salt | `security.py`; no bcrypt dependency by design |
| JWT | HS256, secret ≥32 enforced in prod, 60-min expiry | No revocation list — short expiry is the mitigation; rotate `SECRET_KEY` to invalidate all |
| Stream keys | Fernet at rest, write-only API, scrubbed logs/events/WS, argv-only spawn | Key appears in ffmpeg argv (standard; visible to same-host root only) |
| Encryption key mgmt | `STREAMVAULT_ENCRYPTION_KEY` required in prod, validated as Fernet key at startup | Rotation = documented ops task (decrypt-with-old/encrypt-with-new per credential row); prefer cloud KMS envelope in future |
| HTTPS | Proxy terminates TLS; self-signed fallback ONLY if no cert mounted (loud log) | Mount real certs in production; HSTS when https |
| Cookies | Bearer tokens, no session cookies in API → no CSRF cookie surface | Desktop stores token in localStorage (Electron profile); acceptable, note XSS hygiene in renderer |
| WebSocket auth | Token required (query). **Residual:** tokens in URLs can land in proxy logs — mitigate by short expiry + log scrubbing at proxy | |
| CORS | Allow-list env; prod rejects `*` | |
| Rate limits | Per-IP in-process (auth routes) + middleware | **Residual:** multi-instance prod should move limits to Redis |
| Uploads | Extension allow-list, size limit enforced **while streaming to disk**, storage keys server-generated (no traversal), ffprobe validation when available | |
| Command injection | Argument arrays only; user values never enter shell strings | Concat list escapes single quotes |
| SQL injection | SQLAlchemy ORM parameterized everywhere | |
| Postgres/Redis | Not published on host (compose internal network), passwords required, Redis `--requirepass` | |
| Docker | Non-root (10001/10002), `no-new-privileges`, resource + log limits, pinned tags (nginx-rtmp tag to re-verify at build time) | Images unsigned — pin by digest in your registry for promotion |
| SSH/cloud | HCLOUD_TOKEN env-only; provisioning gate refuses without confirmation; SSH keys referenced by ID only | Keep token scoped; rotate on personnel change |
| Firewall | 80/443 public via proxy; 1935 RTMP input should be IP-restricted at Hetzner firewall to bridge/encoder IPs; 8000/9090 loopback only | Set Hetzner firewall rules during provisioning (manual step documented in DEPLOYMENT) |
| Secrets in git/images/logs | `.env` git-ignored; images copy code only; scrubbing tests assert key absence | |
| Backups | One-click backup service; files must be encrypted at rest by your storage layer (documented requirement) | Backup encryption is a deployment obligation, not yet automated KMS |

## Residual risks accepted/documented
1. WS tokens in URLs (proxy log hygiene). 2. In-process rate limiting (move to Redis at scale). 3. Local fallback-source bridge security depends on the capture PC. 4. FFmpeg argv contains the destination URL in process listings on the worker host — restrict host access accordingly.
