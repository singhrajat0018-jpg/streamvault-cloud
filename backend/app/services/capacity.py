"""Phase 9 multi-stream capacity, placement and orchestration.

Single source of truth for:
- effective global concurrent-stream limit (admin-configurable, default 5)
- per-stream resource estimates from benchmark-calibrated capacity profiles
- cloud-server registry (register / heartbeat / health / drain / fail-over)
- resource-aware placement (CPU, RAM, encoding slots, network, disk,
  FFmpeg process count, monthly egress budget) with headroom
- queue promotion (FIFO) when capacity frees or the limit rises
- scale-out demand detection (creates PENDING_APPROVAL requests only;
  paid provisioning still needs explicit approval + budget — see provisioning.py)

DB is truth. A stream holds a reservation only while placed
(assigned_server_id set). Unplaced desired-RUNNING streams are QUEUED.
"""
import os, platform, shutil, socket, json
from datetime import datetime, timezone, timedelta

from ..core.config import settings, PROFILES
from ..models import Stream, StreamingWorker, CloudServer, ScaleRequest, SystemSetting

LIMIT_KEY = "max_concurrent_streams"
PRESET_LIMITS = (5, 10, 25, 50)

def _now(): return datetime.now(timezone.utc)
def _aware(dt): return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

# ---------------------------------------------------------------- limits
def effective_limit(db) -> int:
    """DB admin override > env default (5). Never negative; 0 means admin-set 'no streams'."""
    try:
        row = db.get(SystemSetting, LIMIT_KEY)
        if row and (row.value or "").strip() != "":
            return max(0, int(float(row.value)))
    except Exception:
        pass
    return max(0, int(settings.max_concurrent_streams))

def set_effective_limit(db, value: int) -> int:
    value = int(value)
    if value < 0 or value > 10000:
        raise ValueError("limit must be between 0 and 10000")
    row = db.get(SystemSetting, LIMIT_KEY)
    if row: row.value = str(value)
    else: db.add(SystemSetting(key=LIMIT_KEY, value=str(value)))
    db.commit()
    return value

# ---------------------------------------------------------------- profiles
# Benchmark-calibrated starting points for libx264/veryfast on a modern shared
# vCPU (see services/benchmark.py + docs/PHASE9_MULTISTREAM.md). These are
# RESERVATIONS used for placement, deliberately conservative: measured values
# from a benchmark run on the target instance type should replace them via
# STREAMVAULT_PROFILE_OVERRIDES='{"720p":{"cpu_cores":0.5,...}}' or by editing
# this table after re-benchmarking. CPU is per-stream cores at realtime encode.
PROFILE_RESOURCES = {
    "480p":    {"cpu_cores": 0.35, "ram_gb": 0.35, "disk_mbps": 3.0},
    # 720p/1080p recalibrated from measured runs 2026-12-17 (12-core dev host,
    # libx264 veryfast, realtime): 720p 0.73 cores/stream at x5 load (270 MB RSS),
    # 1080p 1.58 cores/stream at x5 load (540 MB RSS). See docs/PHASE9_MULTISTREAM.md.
    "720p":    {"cpu_cores": 0.75, "ram_gb": 0.55, "disk_mbps": 5.0},
    "1080p":   {"cpu_cores": 1.60, "ram_gb": 0.85, "disk_mbps": 9.0},
    "1080p60": {"cpu_cores": 2.40, "ram_gb": 1.10, "disk_mbps": 14.0},
    "2160p":   {"cpu_cores": 5.00, "ram_gb": 1.80, "disk_mbps": 30.0},
    "4k":      {"cpu_cores": 5.00, "ram_gb": 1.80, "disk_mbps": 30.0},
}
ENCODER_CPU_FACTOR = {  # relative to libx264 veryfast = 1.0
    "ultrafast": 0.6, "superfast": 0.8, "veryfast": 1.0, "faster": 1.15,
    "fast": 1.4, "medium": 1.7, "slow": 2.4,
    "h264_nvenc": 0.15, "hevc_nvenc": 0.2, "h264_qsv": 0.2, "h264_amf": 0.2,
    "libx264": 1.0, "libx265": 2.2,
}

def _profile_overrides() -> dict:
    raw = os.environ.get("STREAMVAULT_PROFILE_OVERRIDES", "")
    if not raw: return {}
    try: return json.loads(raw) or {}
    except Exception: return {}

def estimate_for_stream(stream) -> dict:
    """Per-stream resource accounting estimate. Streams are NOT assumed identical."""
    profile = (getattr(stream, "profile", "") or "1080p").lower()
    base = dict(PROFILE_RESOURCES.get(profile) or {})
    if not base:
        # custom / unknown: interpolate from pixel count vs 720p
        w = getattr(stream, "custom_width", None) or 1280
        h = getattr(stream, "custom_height", None) or 720
        px = max(1.0, (w * h) / (1280 * 720))
        base = {"cpu_cores": 0.65 * px, "ram_gb": 0.55 * (0.7 + 0.3 * px), "disk_mbps": 5.0 * px}
    fps = getattr(stream, "fps", 30) or 30
    fps_factor = max(0.5, fps / 30.0)
    encoder = (getattr(stream, "encoder", "") or settings.encoder or "libx264").lower()
    preset_factor = 1.0
    # encoder string may be just codec name; preset factor defaults to 1.0 (veryfast build in worker.py)
    factor = ENCODER_CPU_FACTOR.get(encoder, 1.0) * preset_factor
    ov = _profile_overrides().get(profile) or {}
    cpu = float(ov.get("cpu_cores", base["cpu_cores"] * fps_factor * factor))
    ram = float(ov.get("ram_gb", base["ram_gb"]))
    disk = float(ov.get("disk_mbps", base["disk_mbps"] * fps_factor))
    vkbps = float(getattr(stream, "video_bitrate_kbps", 0) or 0)
    akbps = float(getattr(stream, "audio_bitrate_kbps", 0) or 0)
    if not vkbps and profile in PROFILES: vkbps = PROFILES[profile]["video_kbps"]
    egress_kbps = vkbps + akbps
    # monthly egress at 24/7 from cost formula (bits/s * 2592000 / 8 / 1e9)
    monthly_gb = egress_kbps * 1000 * 2_592_000 / 8 / 1e9
    return {"profile": profile, "cpu_cores": round(cpu, 3), "ram_gb": round(ram, 3),
            "disk_mbps": round(disk, 2), "egress_kbps": egress_kbps,
            "monthly_egress_gb": round(monthly_gb, 2), "slots": 1}

# ---------------------------------------------------------------- host sampling (stdlib only)
def _total_ram_gb() -> float:
    try:
        if platform.system() == "Linux":
            for line in open("/proc/meminfo"):
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 / 1024
        if platform.system() == "Windows":
            import ctypes
            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("mem", ctypes.c_ulong), ("t", ctypes.c_ulonglong),
                            ("a", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("rsvd", ctypes.c_ulonglong)]
            m = MS(); m.l = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)): return m.t / 1024 ** 3
        if platform.system() == "Darwin":
            import subprocess
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout.strip()
            if out: return int(out) / 1024 ** 3
    except Exception:
        pass
    return 0.0

def _cpu_util_pct() -> float:
    try:
        if hasattr(os, "getloadavg"):
            return round(min(100.0, os.getloadavg()[0] / max(1, os.cpu_count() or 1) * 100), 1)
    except Exception:
        pass
    return 0.0

def sample_host() -> dict:
    disk_gb = 0.0
    try: disk_gb = shutil.disk_usage(os.getcwd()).total / 1024 ** 3
    except Exception: pass
    return {"vcpu": float(os.cpu_count() or 0), "ram_gb": round(_total_ram_gb(), 2),
            "disk_gb": round(disk_gb, 1), "cpu_util_pct": _cpu_util_pct()}

# ---------------------------------------------------------------- server registry
def server_dto(db, s: CloudServer) -> dict:
    committed = committed_for_server(db, s.id)
    slots = s.max_worker_slots or effective_limit(db)
    return {"id": s.id, "name": s.name or s.host_id, "host_id": s.host_id, "provider": s.provider,
            "provider_server_id": s.provider_server_id, "instance_type": s.instance_type,
            "status": s.status, "draining": bool(s.draining),
            "vcpu": s.vcpu, "ram_gb": s.ram_gb, "disk_gb": s.disk_gb, "disk_mbps": s.disk_mbps,
            "network_egress_mbps": s.network_egress_mbps,
            "monthly_egress_budget_gb": s.monthly_egress_budget_gb,
            "max_worker_slots": slots, "reserved_slots": committed["streams"],
            "available_slots": max(0, slots - committed["streams"]),
            "cpu_util_pct": s.cpu_util_pct, "ram_util_pct": s.ram_util_pct,
            "reserved_cpu_cores": round(committed["cpu_cores"], 3),
            "reserved_ram_gb": round(committed["ram_gb"], 3),
            "reserved_egress_kbps": committed["egress_kbps"],
            "reserved_monthly_egress_gb": round(committed["monthly_egress_gb"], 1),
            "ffmpeg_process_count": s.ffmpeg_process_count,
            "monthly_cost_usd": s.monthly_cost_usd,
            "last_heartbeat_at": str(s.last_heartbeat_at) if s.last_heartbeat_at else None,
            "health_age_seconds": round((_now() - _aware(s.last_heartbeat_at)).total_seconds(), 1) if s.last_heartbeat_at else None,
            "created_at": str(s.created_at) if s.created_at else None}

def register_server(db, host_id: str, *, name="", provider="local", provider_server_id="", instance_type="",
                    vcpu=0, ram_gb=0, disk_gb=0, disk_mbps=0, network_egress_mbps=0,
                    monthly_egress_budget_gb=0, max_worker_slots=0, monthly_cost_usd=0,
                    cpu_util_pct=None, ram_util_pct=None, ffmpeg_process_count=None) -> CloudServer:
    host_id = (host_id or "").strip()
    if not host_id: raise ValueError("host_id is required")
    s = db.query(CloudServer).filter(CloudServer.host_id == host_id).first()
    if not s:
        s = CloudServer(host_id=host_id, status="REGISTERING")
        db.add(s)
    s.name = name or s.name or host_id
    s.provider = provider or s.provider
    if provider_server_id: s.provider_server_id = str(provider_server_id)
    if instance_type: s.instance_type = instance_type
    # explicit positive capacities overwrite; zeros mean 'unspecified' on re-register
    if vcpu: s.vcpu = float(vcpu)
    if ram_gb: s.ram_gb = float(ram_gb)
    if disk_gb: s.disk_gb = float(disk_gb)
    if disk_mbps: s.disk_mbps = float(disk_mbps)
    if network_egress_mbps: s.network_egress_mbps = float(network_egress_mbps)
    if monthly_egress_budget_gb: s.monthly_egress_budget_gb = float(monthly_egress_budget_gb)
    if max_worker_slots: s.max_worker_slots = int(max_worker_slots)
    if monthly_cost_usd: s.monthly_cost_usd = float(monthly_cost_usd)
    if cpu_util_pct is not None: s.cpu_util_pct = float(cpu_util_pct)
    if ram_util_pct is not None: s.ram_util_pct = float(ram_util_pct)
    if ffmpeg_process_count is not None: s.ffmpeg_process_count = int(ffmpeg_process_count)
    if s.status not in ("DRAINING", "DECOMMISSIONED"):
        s.status = "HEALTHY"
    s.last_heartbeat_at = _now(); s.updated_at = _now()
    db.commit(); db.refresh(s)
    return s

def ensure_local_server(db, host_id: str, ffmpeg_process_count: int = 0) -> CloudServer:
    """Register/heartbeat THIS worker host. Capacities: explicit env overrides, else
    auto-detected host totals (with documented reference floors only when detection
    returns nothing). Created once; later ticks refresh metrics/heartbeat, not totals,
    so an operator-registered capacity is never silently overwritten."""
    existing = db.query(CloudServer).filter(CloudServer.host_id == host_id).first()
    if existing and existing.vcpu > 0:
        existing.cpu_util_pct = _cpu_util_pct()
        existing.ffmpeg_process_count = ffmpeg_process_count
        existing.last_heartbeat_at = _now(); existing.updated_at = _now()
        if existing.status == "REGISTERING": existing.status = "HEALTHY"
        db.commit(); db.refresh(existing)
        return existing
    host = sample_host()
    vcpu = settings.local_server_vcpu or host["vcpu"] or 4.0
    ram = settings.local_server_ram_gb or host["ram_gb"] or 8.0
    return register_server(
        db, host_id, name=host_id, provider="local",
        vcpu=vcpu, ram_gb=ram, disk_gb=host["disk_gb"],
        disk_mbps=settings.local_server_disk_mbps or 0,
        network_egress_mbps=settings.local_server_egress_mbps or 0,
        monthly_egress_budget_gb=settings.monthly_egress_budget_gb or 0,
        max_worker_slots=settings.local_server_slots or 0,
        cpu_util_pct=host["cpu_util_pct"], ffmpeg_process_count=ffmpeg_process_count)

def server_is_fresh(s: CloudServer, stale_seconds: int | None = None) -> bool:
    if not s.last_heartbeat_at: return False
    limit = settings.server_stale_seconds if stale_seconds is None else stale_seconds
    return (_now() - _aware(s.last_heartbeat_at)).total_seconds() <= limit

def mark_server_failed(db, server: CloudServer, reason: str) -> dict:
    """Fail over: mark server FAILED, unplace its streams (they re-queue and are
    re-placed on survivors by the promotion sweep). Streams are NEVER reported
    LIVE by this path — they go back to QUEUED until a worker confirms frames."""
    server.status = "FAILED"; server.updated_at = _now(); db.commit()
    affected = db.query(Stream).filter(Stream.assigned_server_id == server.id,
                                       Stream.desired_state == "RUNNING").all()
    ids = []
    for st in affected:
        st.assigned_server_id = None
        st.reserved_cpu_cores = 0; st.reserved_ram_gb = 0; st.reserved_egress_kbps = 0
        st.state = "QUEUED"; st.queued_at = _now()
        st.placement_reason = f"server {server.host_id} failed ({reason}); awaiting re-placement"
        ids.append(st.id)
    db.commit()
    return {"server_id": server.id, "host_id": server.host_id, "affected_streams": ids}

def detect_failed_servers(db, *, stale_seconds: int | None = None, exclude_host_id: str = "") -> list:
    """Heartbeat-timeout detection. The calling worker's own host is excluded
    (it is definitionally alive). Returns failover summaries."""
    out = []
    for s in db.query(CloudServer).filter(CloudServer.status.in_(["HEALTHY", "REGISTERING"])).all():
        if s.host_id == exclude_host_id: continue
        if not server_is_fresh(s, stale_seconds):
            out.append(mark_server_failed(db, s, "heartbeat timeout"))
    return out

def drain_server(db, server: CloudServer, drain: bool = True) -> CloudServer:
    server.draining = bool(drain)
    server.status = "DRAINING" if drain else "HEALTHY"
    server.updated_at = _now(); db.commit(); db.refresh(server)
    return server

def sync_cloud_servers(db, provider) -> dict:
    """Worker discovery from the provider: register/update every provider server
    as a CloudServer row (HEALTHY only when the provider says running)."""
    servers = provider.list_servers()
    seen = []
    for ps in servers:
        pid = str(ps.get("id", ""))
        host_id = f"{provider.name}:{pid}" if pid else ""
        if not host_id: continue
        running = (ps.get("status") or "") == "running"
        row = register_server(db, host_id, name=ps.get("name") or host_id, provider=provider.name,
                              provider_server_id=pid, instance_type=ps.get("server_type") or "")
        if not running and row.status == "HEALTHY":
            row.status = "REGISTERING"; db.commit()
        seen.append(row.id)
    return {"provider": provider.name, "discovered": len(seen), "server_ids": seen}

# ---------------------------------------------------------------- accounting / placement
def active_streams(db) -> list:
    """Placed streams holding reservations (the concurrency-limit population)."""
    return db.query(Stream).filter(Stream.assigned_server_id.isnot(None),
                                   Stream.desired_state == "RUNNING").all()

def committed_for_server(db, server_id: str) -> dict:
    rows = db.query(Stream).filter(Stream.assigned_server_id == server_id,
                                   Stream.desired_state == "RUNNING").all()
    return {"streams": len(rows),
            "cpu_cores": sum(s.reserved_cpu_cores or 0 for s in rows),
            "ram_gb": sum(s.reserved_ram_gb or 0 for s in rows),
            "egress_kbps": sum(s.reserved_egress_kbps or 0 for s in rows),
            "monthly_egress_gb": sum((s.reserved_egress_kbps or 0) * 1000 * 2_592_000 / 8 / 1e9 for s in rows)}

def _server_fits(db, server: CloudServer, est: dict) -> tuple[bool, str]:
    if server.status in ("FAILED", "DECOMMISSIONED"): return False, f"server {server.host_id} is {server.status}"
    if server.draining or server.status == "DRAINING": return False, f"server {server.host_id} is draining"
    if not server_is_fresh(server): return False, f"server {server.host_id} heartbeat stale"
    limit = effective_limit(db)
    slots_cap = server.max_worker_slots or limit
    c = committed_for_server(db, server.id)
    headroom = min(1.0, max(0.05, settings.capacity_headroom or 0.8))
    if slots_cap and c["streams"] + est["slots"] > slots_cap:
        return False, f"server {server.host_id} worker slots full ({c['streams']}/{slots_cap})"
    if server.vcpu and c["cpu_cores"] + est["cpu_cores"] > server.vcpu * headroom:
        return False, (f"insufficient CPU on {server.host_id}: needs {est['cpu_cores']} cores, "
                       f"{server.vcpu * headroom - c['cpu_cores']:.2f} usable (of {server.vcpu} vCPU at {headroom:.0%})")
    if server.ram_gb and c["ram_gb"] + est["ram_gb"] > server.ram_gb * headroom:
        return False, (f"insufficient RAM on {server.host_id}: needs {est['ram_gb']} GB, "
                       f"{server.ram_gb * headroom - c['ram_gb']:.2f} GB usable (of {server.ram_gb} GB at {headroom:.0%})")
    if server.network_egress_mbps and c["egress_kbps"] + est["egress_kbps"] > server.network_egress_mbps * 1000 * headroom:
        return False, f"network egress budget exceeded on {server.host_id}"
    if server.disk_mbps and c["streams"] >= 0:
        disk_used = sum(estimate_for_stream(s)["disk_mbps"] for s in
                        db.query(Stream).filter(Stream.assigned_server_id == server.id,
                                                Stream.desired_state == "RUNNING").all())
        if disk_used + est["disk_mbps"] > server.disk_mbps * headroom:
            return False, f"disk throughput budget exceeded on {server.host_id}"
    # monthly egress budget: platform budget wins when set, else per-server budget
    budget = settings.monthly_egress_budget_gb or server.monthly_egress_budget_gb
    if budget:
        total_gb = sum((s.reserved_egress_kbps or 0) * 1000 * 2_592_000 / 8 / 1e9 for s in active_streams(db))
        if total_gb + est["monthly_egress_gb"] > budget:
            return False, f"monthly egress budget exceeded ({budget} GB/mo platform budget)"
    return True, "fits"

def choose_server(db, stream, est: dict | None = None):
    """Best-fit placement: among servers that fit, pick the most-loaded that
    still fits (bin-packing keeps headroom consolidated), tie-break by host id.
    Returns (server_or_None, reason)."""
    est = est or estimate_for_stream(stream)
    candidates = []
    reasons = []
    for s in db.query(CloudServer).all():
        ok, why = _server_fits(db, s, est)
        if ok:
            c = committed_for_server(db, s.id)
            load = (c["cpu_cores"] / s.vcpu) if s.vcpu else 0
            candidates.append((-load, s.host_id, s))
        else:
            reasons.append(why)
    if not candidates:
        return None, "; ".join(reasons[:3]) or "no registered cloud servers"
    candidates.sort(key=lambda t: (t[0], t[1]))
    return candidates[0][2], "fits"

def place_stream(db, stream, server: CloudServer, est: dict | None = None) -> dict:
    """Grant a reservation. Caller (supervisor) then starts the worker if local."""
    est = est or estimate_for_stream(stream)
    stream.assigned_server_id = server.id
    stream.reserved_cpu_cores = est["cpu_cores"]; stream.reserved_ram_gb = est["ram_gb"]
    stream.reserved_egress_kbps = est["egress_kbps"]
    stream.queued_at = None; stream.placement_reason = f"placed on {server.host_id}"
    db.commit()
    return est

def release_placement(db, stream) -> None:
    stream.assigned_server_id = None
    stream.reserved_cpu_cores = 0; stream.reserved_ram_gb = 0; stream.reserved_egress_kbps = 0
    db.commit()

def queue_stream(db, stream, reason: str) -> None:
    if not stream.queued_at: stream.queued_at = _now()
    stream.state = "QUEUED"; stream.placement_reason = reason[:500]
    db.commit()

# ---------------------------------------------------------------- scale-out demand
def maybe_request_scaleout(db, reason: str = "") -> ScaleRequest | None:
    """Create (deduped) a PENDING_APPROVAL scale request when desired demand
    exceeds placed capacity and the global limit allows more streams.
    NEVER provisions anything — approval lives in the API/provisioning flow."""
    if settings.is_local_pc():
        return None  # local edition: no cloud machines to provision (Phase 2)
    queued = db.query(Stream).filter(Stream.desired_state == "RUNNING",
                                     Stream.assigned_server_id.is_(None),
                                     Stream.state == "QUEUED").count()
    if queued == 0: return None
    if len(active_streams(db)) >= effective_limit(db):
        return None  # blocked by config limit, not infra: raising the limit is the fix, not a server
    pending = db.query(ScaleRequest).filter(ScaleRequest.status == "PENDING_APPROVAL").first()
    if pending: return pending
    est_cost = 0.0
    try:
        from .cost import estimate as cost_estimate
        est_cost = cost_estimate(instance_type=settings.scale_instance_type, streams=queued)["monthly_total_usd"]
    except Exception:
        pass
    req = ScaleRequest(status="PENDING_APPROVAL", instance_type=settings.scale_instance_type,
                       estimated_monthly_usd=est_cost, requested_by="system",
                       reason=f"{queued} stream(s) queued for capacity. {reason}"[:1000])
    db.add(req); db.commit(); db.refresh(req)
    return req

# ---------------------------------------------------------------- dashboard aggregation
def capacity_dashboard(db) -> dict:
    limit = effective_limit(db)
    streams = db.query(Stream).all()
    servers = db.query(CloudServer).all()
    active = active_streams(db)
    queued = [s for s in streams if s.desired_state == "RUNNING" and not s.assigned_server_id and s.state == "QUEUED"]
    live = [s for s in streams if s.state in ("LIVE", "FALLBACK")]
    failed = [s for s in streams if s.state == "FAILED"]
    wk_live = db.query(StreamingWorker).filter(StreamingWorker.status == "LIVE").all()
    total_bitrate = sum(w.bitrate_kbps or 0 for w in wk_live) or sum(s.reserved_egress_kbps or 0 for s in active)
    # Fleet cost: sum registered server costs; fall back to one scale-instance quote when none costed.
    fleet_monthly = round(sum(s.monthly_cost_usd or 0 for s in servers), 2)
    est_monthly = None
    if servers and fleet_monthly == 0:
        try:
            from .cost import estimate as cost_estimate
            per = cost_estimate(instance_type=settings.scale_instance_type, streams=max(1, len(active)))["monthly_total_usd"]
            est_monthly = round(per * len([s for s in servers if s.status not in ("FAILED", "DECOMMISSIONED")]), 2)
        except Exception: pass
    # CPU/RAM utilization: prefer live worker-host samples; else committed/ capacity ratio.
    healthy = [s for s in servers if s.status == "HEALTHY"]
    cpu_pct = round(sum(s.cpu_util_pct or 0 for s in healthy) / len(healthy), 1) if healthy else 0.0
    ram_pct = round(sum(s.ram_util_pct or 0 for s in healthy) / len(healthy), 1) if healthy else 0.0
    return {
        "limit": limit, "preset_limits": list(PRESET_LIMITS),
        "configured_streams": len(streams), "active_streams": len(active),
        "live_streams": len(live), "queued_streams": len(queued),
        "failed_streams": len(failed),
        "available_slots": max(0, limit - len(active)),
        "cloud_servers": len(servers), "healthy_servers": len(healthy),
        "cpu_utilization_pct": cpu_pct, "ram_utilization_pct": ram_pct,
        "total_outbound_kbps": round(total_bitrate, 1),
        "total_outbound_mbps": round(total_bitrate / 1000, 3),
        "estimated_monthly_expenditure_usd": fleet_monthly if fleet_monthly else est_monthly,
        "monthly_budget_usd": settings.monthly_budget_usd or None,
        "servers": [server_dto(db, s) for s in servers],
        "queued": [{"id": s.id, "name": s.name, "reason": s.placement_reason,
                    "queued_at": str(s.queued_at) if s.queued_at else None} for s in queued],
    }
