# STREAMVAULT CLOUD — Architecture

## Principle
The desktop is a **control center only**. All long-running work runs in cloud
`worker` processes independent of the desktop and of the user's PC. Desired
state lives in PostgreSQL; workers reconcile against it on boot and on a
heartbeat tick. Nothing important lives only in RAM.

```
Electron/React desktop ──HTTPS/WSS──▶ FastAPI control plane ──▶ PostgreSQL (desired state, leases, events)
        ▲                                  │  Redis (locks, pub/sub queues)      ▲
        │                                  ▼                                       │
        │                            Supervisor ── spawns/leases ──▶ FFmpegWorker(s) ──RTMPS──▶ YouTube
Local source bridge ──RTMP(S)/SRT+heartbeat──▶ Input gateway (cloud) ──▶ worker input ──▶ RTMPS
Media upload ──multipart──▶ Object storage (S3/local) ──read by──▶ FFmpegWorker
```

## Cloud provider choice & cost (the deciding constraint: 24/7 egress)
A 1080p stream at 6,000 kbps emits 750 KB/s ≈ **64.8 GB/day ≈ 1.95 TB/month per stream**.
- AWS EC2 egress ≈ $0.09/GB ⇒ ≈ **$175/mo/stream in egress alone** — unsuitable.
- Fly.io/Railway/Render: persistent machines exist, but per-Machine bandwidth + always-on
  CPU pricing is workable yet pricier per TB and opaque for sustained RTMPS.
- **Recommended: Hetzner Cloud (CPX dedicated vCPU) or Hetzner dedicated/OVH bare metal**
  — 20 TB included egress on CPX, fixed monthly price, raw Docker hosts. Object storage:
  Hetzner Object Storage / S3-compatible. Managed Postgres/Redis optional (compose services
  on the same host are acceptable at small scale; move to managed when multi-host).
`app/core/cloud.py` is the provider abstraction (`CloudProvider` protocol:
heartbeat capacity, worker registration) so the host can change without touching
business logic. **Never** Lambda/serverless for encoding.

Multi-host scaling: workers are stateless given Postgres leases; add hosts by
running more `worker` replicas — the DB lease (`StreamingWorker.lease_expires_at`
+ unique active-worker constraint) guarantees one owner per stream.

## State machine (enforced in `app/streaming/state_machine.py`)
CREATED → VALIDATING → QUEUED → STARTING → CONNECTING → LIVE (↔ RECONNECTING ↔ FALLBACK) → STOPPING → STOPPED / FAILED.
Invalid transitions raise; LIVE requires confirmed advancing frames from FFmpeg stderr stats.

## Loop engine
One FFmpeg process per active source: `-stream_loop -1 -f concat` over a generated
concat list, re-encoded to a **single consistent ladder** (scale+pad to profile,
fps filter, AAC) so transitions have no black screens/garbage timestamps; output
`-f flv rtmps://…/<key>`. Key appended server-side at spawn, never logged/returned.

## Failover
Supervisor tick (5s): (1) reap dead workers → backoff restart (idempotent,
lease-checked); (2) live-input heartbeat age > timeout ⇒ switch worker source to
fallback playlist (state FALLBACK), keep publishing; (3) heartbeat returns ⇒
switch back once input is stable. Local camera **cannot** work with PC off —
the UI says so; pre-recorded mode is the PC-off path.

## Reconciliation (crash/deploy safety)
On boot the supervisor loads streams with `desired_state=RUNNING`, acquires/renews
leases, and starts workers — but first checks the existing worker row/process;
it never blindly double-starts a broadcast already owned by a live lease.

## Risks & mitigations
| Risk | Mitigation |
|---|---|
| Duplicate YouTube broadcasts | DB lease + unique constraint + idempotent start |
| Key leakage | Fernet at rest, masked in DTOs/logs, argv-only spawn |
| Runaway cloud cost | Plan limits (concurrent/resolution/bitrate/storage) enforced server-side |
| FFmpeg dies silently | stderr stats parser, heartbeat, restart counter + events |
| Redis/Postgres outage | DB is source of truth; Redis is cache/lock accelerator only |
