# PHASE 9N — Production Acceptance Report

Environment: Windows dev machine, Python 3.13, Node 24. **No Docker, no Hetzner/Google/YouTube credentials** were available during execution — items needing them are marked NOT EXECUTED, never PASS. Evidence = the executed pytest suite (47 passed, including an 11-test multi-stream capacity/placement module `backend/app/services/capacity.py`+`benchmark.py` present in the tree), generated media encodes, and generated soak JSON (`docs/reports/SHORT_SOAK.md`).

| ID | Test | Result | Evidence / procedure |
|---|---|---|---|
| A | Build Docker images | **NOT EXECUTED** | No Docker on machine. Dockerfiles hardened (multi-stage, non-root, pinned, ffmpeg asserted at build). Run `docker compose build` on target host. |
| B | Start full compose stack | **NOT EXECUTED** | Same. `docker compose up -d --build` per PHASE_9_DEPLOYMENT. |
| C | Verify Postgres & Redis | **NOT EXECUTED** | SQLite + in-process broker tested locally; pg_dump path implemented, restore procedure documented, not run against live PG. |
| D | Verify real FFmpeg/ffprobe | **PASS (FFmpeg) / NOT EXECUTED (ffprobe binary)** | Real FFmpeg 9.0.2: `test_real_ffmpeg_capabilities` (libx264, aac, rtmps present). imageio-ffmpeg ships no ffprobe; media validated via `ffmpeg -i`. Worker image installs both. |
| E | Upload real media | **PASS** | Programmatically generated H.264/AAC MP4s uploaded through API (initiate/complete + multipart), probed, playlisted. |
| F | Start actual YouTube broadcast | **NOT EXECUTED** | No account/key. Manual procedure in `YOUTUBE_VALIDATION.md`. OAuth service implemented + mocked-transport tested. |
| G | Verify real frames/bitrate | **PASS** | Real encode test: frames advancing, bitrate>0, `OUTPUT_ACTIVE`; 90 s soak: 2,719 frames, avg 1,541.6 kbps. |
| H | Desktop can disconnect | **PASS (local process separation)** | Full lifecycle driven over HTTP against a detached server process (desktop-equivalent client); server/worker independent of client process. Physical Electron close/open not clicked through in this session. |
| I | Windows shutdown independence | **NOT EXECUTED** | Genuine physical test required (procedure in report notes below). A simulated shutdown is NOT substituted. |
| J | Kill actual streaming worker | **PASS (subprocess kill)** | Lifecycle test kills the worker FFmpeg-subprocess; supervisor detects, marks RECONNECTING, restarts. (Cloud-host kill = same mechanism, unverified on cloud.) |
| K | Recovery + no duplicates | **PASS** | Restart budget, lease fencing epoch, idempotent start tests; single worker asserted. |
| L | Reboot cloud server | **NOT EXECUTED** | No cloud host. Compose `restart: unless-stopped` + reconciliation designed for it; unverified. |
| M | State reconciliation | **PASS** | RAM-registry-loss reconcile test + continuous tick reconciliation. |
| N | 24-hour soak | **NOT EXECUTED** | 90 s short soak PASS (see reports/24_HOUR_SOAK_TEST.md). Command to run the real 24 h test documented there. |
| O | Restore DB backup | **PASS (SQLite) / NOT EXECUTED (Postgres)** | Snapshot round-trip + retention tested; PG restore documented in DISASTER_RECOVERY. |

## Dimensions summary (§17)
1. Implemented: everything in Phase 9 scope except live-cloud execution. 2. Locally tested: 36/36 pytest incl. real FFmpeg encode + 90 s soak. 3. Docker tested: **no**. 4. Cloud deployed: **no** (no credentials; provisioning implemented behind explicit confirmation). 5. Real YouTube tested: **no**. 6. Real shutdown tested: **no**. 7. 24-hour soak tested: **no**. 8. Still pending: A, B, C(PG), F, I, L, N, O(PG) — exact procedures in the linked docs.

## Manual PC-shutdown procedure (TEST I) — for the operator
1. Cloud stream LIVE (pre-recorded playlist) verified in YouTube Studio. 2. Close desktop. 3. Shut down the Windows PC completely. 4. Observe from phone/other device: broadcast continues + playlist loops. 5. Power PC back on, open desktop: state still LIVE, uptime continuous. Record timestamps/evidence here when executed.
