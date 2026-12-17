"""Cloud provider abstraction. Recommended prod host: Hetzner CPX/dedicated (see docs/ARCHITECTURE.md
egress math). Implementations register workers / report capacity; API + supervisor never
depend on a concrete provider. Local/docker = LocalProvider."""
from ..core.config import settings

class CloudProvider:
    name = "abstract"
    def worker_capacity(self): return {"max_streams": settings.max_concurrent_streams}
    def register_worker(self, worker_id): return {"worker_id": worker_id, "provider": self.name, "ok": True}

class LocalProvider(CloudProvider):
    name = "local-docker-worker"

class HetznerProvider(CloudProvider):
    name = "hetzner"
    # fill via env in prod: API token + server id selection happens in provisioning scripts (infrastructure/cloud/)
    def worker_capacity(self): return {"max_streams": settings.max_concurrent_streams, "included_egress_tb": 20}

def get_provider() -> CloudProvider:
    import os
    return HetznerProvider() if os.environ.get("STREAMVAULT_CLOUD_PROVIDER", "").lower() == "hetzner" else LocalProvider()
