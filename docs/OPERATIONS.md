# Operations
- **Is a stream really live?** `GET /monitoring/streams/{id}` — LIVE only when worker reports advancing frames + bitrate. Check `last_frame_at`, `dropped_frames`, worker `restart_count`.
- **Worker died?** Supervisor restarts with exponential backoff (5s→60s cap, max 10) then marks FAILED + event. Kill -9 the worker process to rehearse (TEST 4).
- **Control plane restarted?** Reconciliation on boot re-acquires leases for `desired_state=RUNNING` streams. No duplicate broadcast: lease check first.
- **Live input dropped?** After input timeout the worker switches to fallback playlist (event `FALLBACK_ACTIVATED`); YouTube broadcast stays up. Input return ⇒ `FALLBACK_RESTORED`.
- **Disk/logs:** StreamEvents retained per `STREAMVAULT_LOG_RETENTION_DAYS` (prune job in scheduler). Object storage lifecycle rules recommended in bucket policy.
- **Cost guardrails:** plan limits enforced at create/start/upload. Alert when storage >85% of plan or concurrent streams at cap.
