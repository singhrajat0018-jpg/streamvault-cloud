"""Cloud provider abstraction + real Hetzner Cloud client (Phase 9B).

Safety rules: no server is created without the provisioning service's explicit
confirmation gate; tokens come from HCLOUD_TOKEN env only; nothing is hardcoded.
The client accepts an injected httpx transport for tests (mocked API, no network)."""
import os
import httpx
from .config import settings

class CloudProvider:
    """Provider abstraction (Phase 9 multi-server). Implementations must never
    create paid resources implicitly — provisioning goes through
    services/provisioning.py's confirmation + budget gate."""
    name = "abstract"
    def worker_capacity(self): return {"max_streams": settings.max_concurrent_streams}
    def register_worker(self, worker_id): return {"worker_id": worker_id, "provider": self.name, "ok": True}
    def configured(self) -> bool: return True
    # --- fleet surface (default: unsupported, honestly) ---
    def list_servers(self): return []
    def get_server(self, server_id): raise NotImplementedError("provider does not expose servers")
    def create_server(self, **kw): raise NotImplementedError("provider does not provision servers")
    def delete_server(self, server_id): raise NotImplementedError("provider does not delete servers")
    def reboot_server(self, server_id): raise NotImplementedError("provider does not reboot servers")
    def server_health(self, server_id) -> dict:
        try:
            s = self.get_server(server_id)
            return {"provider_server_id": str(server_id), "status": s.get("status", "unknown"),
                    "healthy": (s.get("status") or "") == "running"}
        except Exception as e:
            return {"provider_server_id": str(server_id), "status": "unreachable", "healthy": False, "error": str(e)[:200]}

class LocalProvider(CloudProvider):
    name = "local-docker-worker"

class HetznerProvider(CloudProvider):
    name = "hetzner"
    BASE = "https://api.hetzner.cloud/v1"

    def __init__(self, token: str | None = None, transport=None, timeout: float = 30.0):
        self.token = token if token is not None else os.environ.get("HCLOUD_TOKEN", settings.hcloud_token)
        self._transport = transport
        self._timeout = timeout

    def configured(self) -> bool: return bool(self.token)

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.BASE, timeout=self._timeout, transport=self._transport,
                            headers={"Authorization": f"Bearer {self.token}"})

    def _req(self, method: str, path: str, **kw):
        if not self.configured():
            raise RuntimeError("HCLOUD_TOKEN not configured — set it in the server environment (never in code/git)")
        with self._client() as c:
            r = c.request(method, path, **kw)
            r.raise_for_status()
            return r.json() if r.content else {}

    # --- servers ---
    def list_servers(self): return self._req("GET", "/servers").get("servers", [])
    def get_server(self, server_id): return self._req("GET", f"/servers/{server_id}").get("server", {})
    def create_server(self, *, name: str, server_type: str, image: str, ssh_key_ids=None, labels=None):
        payload = {"name": name, "server_type": server_type, "image": image}
        if ssh_key_ids: payload["ssh_keys"] = ssh_key_ids
        if labels: payload["labels"] = labels
        return self._req("POST", "/servers", json=payload)
    def delete_server(self, server_id): return self._req("DELETE", f"/servers/{server_id}")
    def reboot_server(self, server_id): return self._req("POST", f"/servers/{server_id}/actions/reboot")
    def poweroff_server(self, server_id): return self._req("POST", f"/servers/{server_id}/actions/poweroff")
    def server_metrics(self, server_id, typ="cpu", start=None, end=None):
        params = {"type": typ}
        if start: params["start"] = start
        if end: params["end"] = end
        return self._req("GET", f"/servers/{server_id}/metrics", params=params)
    def list_server_types(self): return self._req("GET", "/server_types").get("server_types", [])

    def worker_capacity(self): return {"max_streams": settings.max_concurrent_streams, "included_egress_tb": 20}

def get_provider() -> CloudProvider:
    if os.environ.get("STREAMVAULT_CLOUD_PROVIDER", "").lower() == "hetzner":
        return HetznerProvider()
    return LocalProvider()
