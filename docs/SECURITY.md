# Security
- Passwords: PBKDF2-HMAC-SHA256 (600k iters, per-user salt), never stored reversible.
- Sessions: short-lived JWT access tokens (Bearer) + HttpOnly refresh cookie; WS requires the same token.
- Stream keys / OAuth tokens: Fernet-encrypted at rest (`STREAMVAULT_ENCRYPTION_KEY`, rotate via KMS in prod), **write-only via API** — never returned, masked (`••••1234`) nowhere in logs; FFmpeg stderr is scrubbed for the key before persistence.
- FFmpeg spawned from argv arrays only; no shell, no user-interpolated command strings.
- Uploads validated by extension + ffprobe (when present) + size limits; stored under generated keys, never executed.
- Rate limiting on auth endpoints; CORS allow-list from env; audit log on auth/stream/credential mutations.
- HTTPS terminated at the proxy; RTMPS to YouTube uses TLS ingest.
Rotate `STREAMVAULT_SECRET_KEY`/`ENCRYPTION_KEY` on suspected compromise; re-encryption is a documented ops task (decrypt-with-old, encrypt-with-new per StreamCredential row).
