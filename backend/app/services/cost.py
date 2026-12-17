"""Cost intelligence (Phase 9I). Formula per spec:
Monthly GB = bitrate(bits/s) * seconds_in_month(2,592,000 for 24/7x30d) / 8 / 1e9.
Prices come from pricing.json (configurable, dated defaults — not guarantees)."""
import json, os
from ..core.config import settings

_PRICING_PATH = os.path.join(os.path.dirname(__file__), "pricing.json")

def load_pricing() -> dict:
    with open(_PRICING_PATH, encoding="utf-8") as f: return json.load(f)

def monthly_gb(bitrate_kbps: float, hours_per_day: float = 24.0, days: int = 30) -> float:
    bits_per_sec = float(bitrate_kbps) * 1000.0
    seconds = hours_per_day * 3600.0 * days
    return bits_per_sec * seconds / 8.0 / 1_000_000_000.0

def estimate(*, instance_type: str = "cpx31", streams: int = 1, video_bitrate_kbps: float = 6000,
             audio_bitrate_kbps: float = 192, storage_gb: float = 50, hours_per_day: float = 24.0,
             backup: bool = True, pricing: dict | None = None) -> dict:
    p = pricing or load_pricing()
    inst = p["instances"].get(instance_type)
    if not inst: raise ValueError(f"unknown instance type {instance_type}; catalog: {sorted(p['instances'])}")
    total_bitrate = float(video_bitrate_kbps) + float(audio_bitrate_kbps)
    gb_per_stream = monthly_gb(total_bitrate, hours_per_day)
    total_gb = gb_per_stream * max(1, streams)
    included_gb = float(inst.get("included_egress_tb", 0)) * 1000.0
    overage_gb = max(0.0, total_gb - included_gb)
    egress_usd = (overage_gb / 1000.0) * float(p["egress_overage_usd_per_tb"])
    storage_usd = (float(storage_gb) / 1000.0) * float(p["object_storage_usd_per_tb_month"])
    backup_usd = round((float(storage_gb) / 1000.0) * float(p["backup_usd_per_tb_month"]), 4) if backup else 0.0
    compute_usd = float(inst["monthly_usd"])
    monitoring_usd = float(p.get("monitoring_usd_month", 0))
    breakdown = {
        "instance_type": instance_type, "vcpu": inst["vcpu"], "ram_gb": inst["ram_gb"],
        "currency": p.get("currency", "USD"),
        "streams": streams, "total_bitrate_kbps_per_stream": total_bitrate,
        "monthly_gb_per_stream": round(gb_per_stream, 2),
        "monthly_gb_total": round(total_gb, 2),
        "included_egress_gb": included_gb,
        "egress_overage_gb": round(overage_gb, 2),
        "storage_gb": storage_gb,
        "compute_usd": compute_usd, "egress_usd": round(egress_usd, 4),
        "storage_usd": round(storage_usd, 4), "backup_usd": backup_usd,
        "monitoring_usd": monitoring_usd,
    }
    breakdown["monthly_total_usd"] = round(compute_usd + egress_usd + storage_usd + backup_usd + monitoring_usd, 4)
    breakdown["per_stream_monthly_usd"] = round(breakdown["monthly_total_usd"] / max(1, streams), 4)
    breakdown["budget_usd"] = settings.monthly_budget_usd or None
    breakdown["within_budget"] = (settings.monthly_budget_usd == 0 or breakdown["monthly_total_usd"] <= settings.monthly_budget_usd)
    breakdown["warning"] = None if breakdown["within_budget"] else (
        f"estimate ${breakdown['monthly_total_usd']} exceeds configured budget ${settings.monthly_budget_usd}/mo — provisioning blocked")
    breakdown["pricing_note"] = p.get("_note", "")
    return breakdown

def fleet_estimate(*, servers: list, streams_per_server: int = 1, video_bitrate_kbps: float = 6000,
                   audio_bitrate_kbps: float = 192, storage_gb: float = 50, hours_per_day: float = 24.0,
                   pricing: dict | None = None) -> dict:
    """Multi-server fleet cost (Phase 9 §9): per-server compute, total compute,
    bandwidth (per-server included egress buckets), storage, backup, per-broadcast."""
    per_server = []
    total = {"compute_usd": 0.0, "egress_usd": 0.0, "storage_usd": 0.0, "backup_usd": 0.0, "monitoring_usd": 0.0}
    n_streams = 0
    for inst in servers:
        e = estimate(instance_type=inst, streams=streams_per_server, video_bitrate_kbps=video_bitrate_kbps,
                     audio_bitrate_kbps=audio_bitrate_kbps, storage_gb=storage_gb,
                     hours_per_day=hours_per_day, pricing=pricing)
        per_server.append({"instance_type": inst, "monthly_total_usd": e["monthly_total_usd"],
                           "compute_usd": e["compute_usd"], "monthly_gb_total": e["monthly_gb_total"]})
        for k in total: total[k] += e[k]
        n_streams += streams_per_server
    monthly = round(sum(total.values()), 4) if False else round(
        total["compute_usd"] + total["egress_usd"] + total["storage_usd"] + total["backup_usd"] + total["monitoring_usd"], 4)
    return {"servers": per_server, "server_count": len(servers), "streams": n_streams,
            "compute_usd": round(total["compute_usd"], 4), "egress_usd": round(total["egress_usd"], 4),
            "storage_usd": round(total["storage_usd"], 4), "backup_usd": round(total["backup_usd"], 4),
            "monitoring_usd": round(total["monitoring_usd"], 4),
            "monthly_total_usd": monthly,
            "per_broadcast_monthly_usd": round(monthly / max(1, n_streams), 4),
            "budget_usd": settings.monthly_budget_usd or None,
            "within_budget": (settings.monthly_budget_usd == 0 or monthly <= settings.monthly_budget_usd)}

def catalog() -> dict:
    p = load_pricing()
    return {"instances": p["instances"], "egress_overage_usd_per_tb": p["egress_overage_usd_per_tb"],
            "object_storage_usd_per_tb_month": p["object_storage_usd_per_tb_month"], "note": p.get("_note", "")}
