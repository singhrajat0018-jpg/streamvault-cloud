"""Provisioning state machine with cost-confirmation gate (Phase 9B).

PENDING_QUOTE → (explicit confirm + budget check) → PROVISIONING → VERIFYING → READY
Any failure after create → ROLLING_BACK (delete server) → FAILED.
Nothing here creates paid resources without confirm=True and a matching quoted price."""
import time
from .cost import estimate as cost_estimate

TERMINAL_OK = "READY"

class ProvisioningError(RuntimeError): pass

def quote(**kw) -> dict:
    q = cost_estimate(**kw)
    q["state"] = "PENDING_QUOTE"
    q["next_step"] = "POST /cloud/provision with confirm=true and confirm_monthly_usd equal to monthly_total_usd"
    return q

def provision(provider, *, name: str, server_type: str, image: str = "ubuntu-24.04",
              confirm: bool = False, confirm_monthly_usd: float | None = None,
              quote_kwargs: dict | None = None, poll_interval: float = 10.0,
              timeout_seconds: float = 600.0, sleep=time.sleep, now=time.time, labels=None, ssh_key_ids=None) -> dict:
    q = quote(**(quote_kwargs or {"instance_type": server_type}))
    if not confirm:
        raise ProvisioningError("explicit confirmation required: no paid resources are created without confirm=true")
    if confirm_monthly_usd is None or abs(float(confirm_monthly_usd) - q["monthly_total_usd"]) > max(0.01, 0.05 * q["monthly_total_usd"]):
        raise ProvisioningError(f"confirmed price {confirm_monthly_usd} does not match quote {q['monthly_total_usd']} USD/mo (5% tolerance)")
    if not q["within_budget"]:
        raise ProvisioningError(q["warning"] or "over configured budget")
    if hasattr(provider, "configured") and not provider.configured():
        raise ProvisioningError("cloud provider not configured (HCLOUD_TOKEN missing) — refusing to provision")

    state = "PROVISIONING"
    server_id = None
    try:
        try:
            resp = provider.create_server(name=name, server_type=server_type, image=image,
                                          ssh_key_ids=ssh_key_ids, labels=labels or {"streamvault": "worker"})
        except TypeError:
            resp = provider.create_server(name=name, server_type=server_type, image=image, labels=labels or {"streamvault": "worker"})
        server_id = (resp.get("server") or {}).get("id")
        if not server_id: raise ProvisioningError(f"provider returned no server id: {resp}")
        state = "VERIFYING"
        deadline = now() + timeout_seconds
        last = {}
        while now() < deadline:
            last = provider.get_server(server_id)
            status = (last.get("status") or "")
            if status == "running" and last.get("ipv4_address"):
                return {"state": "READY", "server_id": server_id, "ipv4_address": last.get("ipv4_address"),
                        "server_type": server_type, "quote": q, "server": last}
            if status == "error":
                raise ProvisioningError(f"server entered error state: {last}")
            sleep(poll_interval)
        raise TimeoutError(f"server {server_id} not ready within {timeout_seconds}s (last status: {last.get('status')})")
    except Exception as e:
        if server_id:
            try: provider.delete_server(server_id)
            except Exception: pass
            return {"state": "FAILED", "server_id": server_id, "rolled_back": True, "error": str(e), "quote": q}
        return {"state": "FAILED", "rolled_back": False, "error": str(e), "quote": q}
