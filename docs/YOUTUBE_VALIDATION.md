# PHASE 9E — YouTube Live Validation

## Status
- **Implementation:** COMPLETE (manual RTMPS + YouTube Data API v3 OAuth service `backend/app/integrations/youtube.py`).
- **Locally tested:** mocked-transport tests for token exchange, status mapping, ingestion extraction (36/36 suite green).
- **Real YouTube broadcast:** **NOT EXECUTED** — no YouTube account, stream key, or Google OAuth client was available in the Phase 9 execution environment. No result is claimed below that was not observed.

## The critical distinction (enforced in code)
RTMPS ingestion (FFmpeg pushing frames) ≠ public broadcast LIVE. Stream state `LIVE` = worker-confirmed frames. `yt_status` separately tracks: `RTMPS_CONNECTING → RTMPS_CONNECTED → INGESTING → YOUTUBE_TESTING → YOUTUBE_LIVE` (API `lifeCycleStatus=live` only) / `YOUTUBE_ERROR`. Without a bound API broadcast, the UI shows ingestion as API-unverified — never "publicly LIVE".

## Mode A — Manual RTMPS (works today)
1. YouTube Studio → Go Live → stream key. 2. Desktop wizard: paste RTMPS URL + key (write-only, Fernet-encrypted). 3. Start → worker publishes. 4. Verify in YouTube Studio's stream health (and the desktop shows confirmed frames/bitrate).

## Mode B — OAuth (implemented, needs your Google project)
Prerequisites: Google Cloud project with **YouTube Data API v3** enabled; OAuth consent screen; web OAuth client. Set server env `GOOGLE_CLIENT_ID/SECRET`, `STREAMVAULT_GOOGLE_REDIRECT_URI=https://<host>/integrations/youtube/callback`.
Flow: `GET /integrations/youtube/status` → `auth_url` → consent → code → `POST /integrations/youtube/connect {code, stream_id}` (refresh token stored encrypted) → `POST /streams/{id}/youtube/broadcast {title, privacy_status}` (creates broadcast + RTMP stream, binds, stores key encrypted — never returned) → `POST /streams/{id}/start` → `GET /streams/{id}/youtube/status` polls API-confirmed state.

## Manual real-broadcast validation procedure (TEST F/G)
1. Fresh unlisted test broadcast (Mode A first). 2. Upload 2 real videos, playlist, start. 3. Confirm desktop shows frames>0/bitrate>0 and YouTube Studio shows incoming stream healthy. 4. Leave ≥10 min; check playlist loop transition in Studio preview. 5. Stop; confirm stream ends in Studio. 6. Repeat with an invalid key: expect `destination_failed` event + FAILED state, **no** restart loop. Record results in `PHASE_9_ACCEPTANCE_REPORT.md` (add evidence timestamps/screenshots) — until then TEST F remains NOT EXECUTED. Quota note: broadcast create/bind consume Data API quota units; manual mode consumes none.
