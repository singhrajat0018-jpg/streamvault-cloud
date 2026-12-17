# PHASE 9 — Multi-stream autoscaling (initial capacity: 5 simultaneous streams)

Extends the existing control plane + FFmpeg workers. Nothing was rebuilt:
same PostgreSQL models (plus new registry tables), Redis/in-process broker,
worker leases with fencing epochs, FFmpeg engine, and cloud abstraction.

## 1. Capacity management

- **Initial/default global limit: 5** (`STREAMVAULT_MAX_CONCURRENT_STREAMS=5`,
  overridable at runtime by an admin via `PUT /admin/capacity/limit` — presets
  5/10/25/50 or any administrator-defined value; stored in `system_settings`,
  survives restarts).
- The limit is enforced by **placement**, not by rejecting requests:
  starting a stream beyond the limit (or beyond safe server capacity) puts it
  in `QUEUED` with `desired_state=RUNNING`, a FIFO `queued_at`, and a recorded
  reason. A worker tick promotes queued streams in FIFO order whenever a slot
  frees or the limit rises. **The configured maximum is never exceeded** —
  only placed streams (reservation granted) count against it.
- Per-stream accounting: every placed stream reserves CPU cores, RAM, egress
  kbps and a worker slot (`streams.reserved_*`), released on stop/terminal
  failure. Estimates come from benchmark-calibrated profiles (§3), not from
  bitrate alone.

## 2. Multi-server orchestration

`cloud_servers` registry (`services/capacity.py`), one row per worker host:

- **Registration**: a worker registers itself on startup (`worker_main`) and
  heartbeats every supervisor tick (host CPU sample + FFmpeg process count).
  Remote/external hosts can also `POST /cloud/servers/register` +
  `/heartbeat` with an admin JWT or `X-Worker-Token`
  (`STREAMVAULT_WORKER_TOKEN`, over TLS). Provider machines are discovered with
  `POST /cloud/servers/sync` (Hetzner `list_servers`).
- **Health**: heartbeat freshness (`STREAMVAULT_SERVER_STALE_SECONDS`, 45 s).
  Stale non-local servers are marked `FAILED` by any surviving worker's tick.
- **Discovery/assignment**: placement chooses among healthy, non-draining,
  fresh servers (best-fit bin-packing). A stream placed on a remote server is
  started by *that* server's worker tick — the control plane never spawns
  FFmpeg for remote placements (production API is control-plane-only:
  `place_only`).
- **Draining**: `POST /cloud/servers/{id}/drain` stops new placements; running
  streams finish. Undrain re-enables.
- **Replacement**: failed servers' streams re-queue and re-place onto
  survivors automatically; scale-out (§5) adds machines.

Secure communication: workers talk to PostgreSQL/Redis on the private compose
network (mtls/VPC in real deployments); HTTP registration requires the worker
token or admin JWT and must run behind HTTPS. Tokens/secrets are never logged.

## 3. Resource-aware placement

Before granting a reservation, `choose_server`/`_server_fits` check against
80% headroom (`STREAMVAULT_CAPACITY_HEADROOM`) of: vCPU, RAM, worker slots,
network egress Mbps, disk throughput, **and** the monthly egress budget
(platform `STREAMVAULT_MONTHLY_EGRESS_BUDGET_GB` or per-server included
egress). Streams are not assumed identical: estimates vary by profile,
resolution (custom interpolated by pixels), fps, encoder preset factor and
actual configured bitrates.

Default reservations (libx264 veryfast, recalibrated from §8 measurements):
480p 0.35 cores · 720p 0.75 · 1080p 1.60 · 1080p60 2.40 · 2160p 5.0.
Override per deployment with `STREAMVAULT_PROFILE_OVERRIDES` JSON — only
from your own benchmark runs on the target instance type.

## 4. Independent stream workers

Unchanged core design, now placement-aware: one FFmpeg subprocess, lease +
fencing epoch, playlist, encrypted per-stream credential, logs, metrics and
restart budget per stream. Killing one worker cannot terminate others
(verified in tests). A stream is LIVE only after advancing frames with
positive bitrate from its own worker — failover/requeue paths never fake it.

## 5. Automatic scaling (with approval gate)

Demand detection is automatic: queued streams with no fitting server (and
headroom under the global limit) create a deduplicated `PENDING_APPROVAL`
scale request with a priced quote. **No paid resource is ever created
automatically**: provisioning requires an admin to approve
(`POST /cloud/scale-requests/{id}/approve`), which is the explicit
confirmation the existing provisioning service demands, plus its budget
check (`STREAMVAULT_MONTHLY_BUDGET_USD`). With Hetzner configured, approval
provisions, verifies, and registers the server with catalog capacity/cost;
queued streams then place onto it. With the local provider, approval records
intent only — register the real new host when it exists.
`STREAMVAULT_AUTO_PROVISION=1` is an explicit operator opt-in used by the
approval endpoint's caller policy, never a silent default.

## 6. Dashboard

Desktop **Cloud** page + `GET /monitoring/capacity`: configured/active/live/
queued/failed streams, available slots vs limit, cloud server count, CPU/RAM
utilization (host samples), total outbound kbps/Mbps, estimated monthly
expenditure, per-server reserved CPU/RAM/egress/slots, queue reasons,
scale-request approve/reject, drain toggles, benchmark history. Per-stream
start/stop/restart/config remain on the Streams page. Prometheus `/metrics`
gained queued/active/limit/healthy-servers/outbound gauges.

## 7. Failure recovery (all backed by persistent desired state + leases)

| Scenario | Mechanism | Evidence |
|---|---|---|
| FFmpeg crash | restart budget + backoff + stall watchdog | `test_kill_one_worker_recovers_others_untouched`, lifecycle TEST4 |
| Worker heartbeat timeout | lease expiry + server stale detection | `test_machine_failure_fails_over_streams` |
| Cloud machine failure | server FAILED → streams re-queue/re-place; LIVE only via fresh frames | same test (simulated second supervisor + stale heartbeat) |
| Control-plane restart | DB desired_state reconciliation on boot/tick | `test_orchestrator_restart_reconciles_within_limit`, lifecycle TEST7 |
| Redis interruption | broker falls back to in-process; DB remains truth | `test_broker_without_redis_still_delivers` |
| Database reconnection | pooled connections (`pool_pre_ping`), desired-state reconciliation | existing pool config; restart-reconcile test |
| Duplicate workers | placement ownership + lease fencing epoch; dead-server takeover increments epoch | `test_duplicate_worker_prevented_by_lease_and_placement` |
| Network interruption | worker exit → RECONNECTING/backoff; input-loss fallback switching | lifecycle TEST5/6, `classify_ffmpeg_lines` |
| YouTube rejection | auth-failure classifier → terminal FAILED + desired STOPPED, no infinite loop | `test_auth_failure_classifier` (Phase 9), supervisor budget logic |

## 8. Capacity benchmarking — MEASURED (2026-12-17, dev host “Rajat”, 12 cores)

Real FFmpeg 9.0.2 (imageio-ffmpeg), lavfi testsrc2, libx264/veryfast,
realtime-paced, FLV file output, 12 s each (`python -m app.services.benchmark`):

| Workload | Frames | Avg bitrate/stream | Total out | CPU host | CPU/stream | RAM total | Dropped |
|---|---|---|---|---|---|---|---|
| 1×720p | 360 | 3662 kbps | 3.66 Mbps | 3.7% | 0.45 cores | 266 MB | 0 |
| 3×720p | 1080 | 3662 kbps | 10.99 Mbps | 18.5% | 0.74 cores | 799 MB | 0 |
| 5×720p | 1800 | 3662 kbps | 18.31 Mbps | 30.3% | 0.73 cores | 1348 MB | 0 |
| 1×1080p | 360 | 6211 kbps | 6.21 Mbps | 9.8% | 1.17 cores | 540 MB | 0 |
| 5×1080p | 1800 | 6211 kbps | 31.06 Mbps | 65.7% | 1.58 cores | 2705 MB | 0 |

Conclusions: five 720p streams need ≈3.7 cores (≈4 dedicated vCPU at 80%
headroom — a CPX31-class host is the *floor*, with the control plane's other
workloads in mind). Five 1080p streams need ≈7.9 cores and do **not** fit one
CPX31; they need a CPX41-class host (8 vCPU, still tight) or two servers.
These numbers drove the §3 reservations (720p 0.75, 1080p 1.60 cores).
Re-run on the actual target instance type and recalibrate before production
sizing — shared-vCPU cloud hosts throttle differently than this dev machine.

## 9. Cost management

`services/cost.py:fleet_estimate` (multi-server): per-server compute, total
compute, bandwidth over included-egress buckets, object storage, backup,
monitoring, **per-broadcast monthly cost**, budget gate. Registered servers
carry `monthly_cost_usd`; the dashboard sums the fleet. Worked example
(720p, 3660 kbps total/stream → ≈1,186 GB/mo/stream at 24/7): 5 streams ≈
5.9 TB/mo fits one CPX41's included 20 TB; 25 streams ≈ 29.7 TB → overage on
top of compute. Run `GET /monitoring/fleet-cost?servers=cpx41,cpx41&streams_per_server=3`
for live numbers from `pricing.json` (verify provider prices before paying).

## 10. Acceptance tests — evidence matrix (honest)

Executed by `backend/tests/test_multistream.py` (fake-FFmpeg lifecycle paths
with the real supervisor/placement/DB code) unless noted:

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Start five simultaneous broadcasts | **PASS (simulated publish)** | `test_five_simultaneous_independent_workers` — 5 LIVE concurrently |
| 2 | Independent FFmpeg worker each | **PASS** | 5 distinct live PIDs/processes, independent playlists asserted |
| 3 | Each publishes to its YouTube destination | **PARTIAL** | Each worker's argv carries its own stream's encrypted RTMPS destination/key (asserted absent from API/logs); a real publish to a real YouTube channel was **not** executed (no channel credentials on this machine). Real-ffmpeg RTMPS capability verified in Phase 9D tests. |
| 4 | Stop one, other four continue | **PASS** | same test — survivor PIDs unchanged, still LIVE |
| 5 | Kill one worker → individual recovery | **PASS** | `test_kill_one_worker_recovers_others_untouched` |
| 6 | Restart orchestrator → state reconciliation | **PASS** | `test_orchestrator_restart_reconciles_within_limit` (workers dropped, `reconcile()` restores; third stream stays QUEUED at limit 2) |
| 7 | Machine failure → affected-stream recovery | **PASS (simulated machine)** | `test_machine_failure_fails_over_streams` — second supervisor instance = remote machine; heartbeat staleness → FAILED → survivor re-places and reaches LIVE via real frames |
| 8 | Sixth stream queued under limit 5 | **PASS** | `test_sixth_queued_then_promoted_on_limit_raise` |
| 9 | Increase limit → capacity evaluation | **PASS** | same test via admin endpoint at limit 10; oversized-profile rejection in `test_resource_aware_placement_cpu_and_ram` |
| 10 | Desktop shutdown doesn't interrupt broadcasts | **PARTIAL** | Not executed against the Electron app. By construction the desktop is HTTP-control-only: workers are server-side processes owned by worker hosts and reconcile from PostgreSQL; disconnecting any client (incl. the test client between polls) leaves workers untouched. Run the packaged desktop, close it mid-stream, and observe LIVE in a browser/API client for a literal PASS. |

## Operating notes

- Scale ceiling: the design targets 10/25/50 by adding registered worker
  hosts and raising the admin limit — placement, queueing, leases and
  failover are identical at every tier. Validate with §8 benchmarks per
  instance type before committing to a tier.
- New env vars are documented in `.env.example`. Optional second worker in
  compose: `docker compose --profile scale up -d worker-b` (after approval).
