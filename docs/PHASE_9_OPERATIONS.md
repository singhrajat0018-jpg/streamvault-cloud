# PHASE 9 — Operations

## Is it really live?
Stream `state=LIVE` = worker-confirmed advancing frames with positive bitrate. `yt_status` tells the YouTube story separately (`INGESTING` vs API-confirmed `YOUTUBE_LIVE`). Check `/monitoring/streams/{id}` (frames, bitrate, dropped, restarts, lease epoch) and `/monitoring/alerts`.

## Alerts (evaluated from live DB state; webhook via `STREAMVAULT_ALERT_WEBHOOK_URL`)
`stream_failed`, `stream_offline` (desired RUNNING but stopped), `ffmpeg_stalled`, `worker_stale`, `disk_pressure` (>85% storage plan), `database_unavailable`, `redis_unavailable`. Trigger delivery: `POST /monitoring/alerts/notify`. Email: point the webhook at your mail gateway (no mail credentials are stored in-app).

## Failure playbook
- **Worker killed/crashed:** supervisor detects exit/heartbeat loss, restarts with backoff (budget 10/h → terminal FAILED + `restart_budget_exhausted` event; operator fixes cause, presses Start).
- **Bad stream key:** classified `auth_failed` → `destination_failed` event, state FAILED, desired STOPPED, **no restart loop**. Correct key in wizard → Start.
- **Stalled output:** watchdog (>45 s no frames) marks `OUTPUT_STALLED`, recycles the encoder once per detection, counts toward budget.
- **Live input lost:** fallback playlist takes over (broadcast uninterrupted), switches back on return.
- **Control plane / host reboot:** desired state is in Postgres; compose `restart: unless-stopped` brings services back; workers reconcile and reap same-host orphan FFmpeg before restarting publishers. A reboot **does** interrupt the broadcast (YouTube sees a disconnect/reconnect) — events record the gap honestly.
- **Desktop closed / PC off:** pre-recorded streams unaffected (cloud workers). Local-bridge inputs stop with that PC → fallback engages.

## Routine
Daily: check `/monitoring/alerts` + Prometheus. Weekly: verify storage vs plan, review failed streams. Daily backup (cron → `POST /admin/backups`, off-host copy). Quarterly: restore drill (DISASTER_RECOVERY). Rotate `HCLOUD_TOKEN`/JWT secret on personnel change (JWT rotation invalidates sessions).
