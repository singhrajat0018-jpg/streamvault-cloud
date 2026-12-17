"""Object-storage abstraction: local disk (dev) or S3-compatible (prod). Business logic never changes."""
import os
from ..core.config import settings

class Storage:
    def __init__(self):
        self.backend = settings.storage_backend
        self.root = settings.local_storage_dir
        # No import-time filesystem access: the process cwd under a Windows
        # service is System32, where creating ./data would fail. Directory
        # creation happens explicitly via reconfigure() / per-file in put().
        self._s3 = None
        if self.backend == "s3":
            import boto3
            self._s3 = boto3.client("s3", endpoint_url=settings.s3_endpoint or None,
                                    aws_access_key_id=os.environ.get("STREAMVAULT_S3_ACCESS_KEY") or None,
                                    aws_secret_access_key=os.environ.get("STREAMVAULT_S3_SECRET_KEY") or None)

    def reconfigure(self, root: str) -> None:
        """Point the local backend at a new root (Phase 2 local-runtime init:
        ProgramData media dir). Cloud/S3 config is unaffected."""
        self.backend = "local"
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)
        settings.local_storage_dir = self.root

    def _path(self, key): return os.path.join(self.root, key)

    def put(self, key: str, data: bytes):
        if self.backend == "s3":
            self._s3.put_object(Bucket=settings.s3_bucket, Key=key, Body=data); return
        p = self._path(key); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(data)

    def put_file(self, key: str, src_path: str):
        if self.backend == "s3":
            self._s3.upload_file(src_path, settings.s3_bucket, key); return
        p = self._path(key); os.makedirs(os.path.dirname(p), exist_ok=True)
        import shutil; shutil.copyfile(src_path, p)

    def get(self, key: str) -> bytes:
        if self.backend == "s3":
            return self._s3.get_object(Bucket=settings.s3_bucket, Key=key)["Body"].read()
        with open(self._path(key), "rb") as f: return f.read()

    def local_path(self, key: str) -> str:
        """Workers read via local path when backend=local; for S3 they download to a temp file first."""
        return self._path(key)

    def materialize(self, key: str, dest_dir: str) -> str:
        if self.backend == "local": return self._path(key)
        dest = os.path.join(dest_dir, os.path.basename(key))
        if not os.path.exists(dest):
            with open(dest, "wb") as f: f.write(self.get(key))
        return dest

    def delete(self, key: str):
        try:
            if self.backend == "s3": self._s3.delete_object(Bucket=settings.s3_bucket, Key=key)
            elif os.path.exists(self._path(key)): os.remove(self._path(key))
        except Exception: pass

    def exists(self, key: str) -> bool:
        if self.backend == "s3":
            try: self._s3.head_object(Bucket=settings.s3_bucket, Key=key); return True
            except Exception: return False
        return os.path.exists(self._path(key))

storage = Storage()
