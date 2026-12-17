"""Local secret store (Phase 2).

Generates and persists the machine-local secrets under
<data-root>/secrets/:
  app_secret.key     — JWT signing secret (48 random bytes, hex)
  encryption.key     — Fernet key for stream credentials at rest
  local_auth.key     — loopback IPC secret (Electron main holds it; Phase 8)

Protection model (defense in depth, honest about the layering):
1. NTFS ACLs (set by the installer/service-account provisioning, Phase 3/10)
   restrict the directory to the service identity. This is the primary guard.
2. Optional DPAPI wrapping (STREAMVAULT_SECRET_DPAPI=1, default on Windows):
   secrets are CryptProtectData-wrapped with CRYPTPROTECT_LOCAL_MACHINE so
   they survive account changes and can be read by the future
   NT SERVICE\\StreamVault identity — user-scope DPAPI would NOT be readable
   by the service account, which is exactly why machine scope is used.
   Tradeoff (documented): machine-scope DPAPI stops offline exfiltration to
   another machine, not a malicious local process; ACLs cover the latter.
3. If DPAPI is unavailable (non-Windows dev), files are plain with a warning.

Secrets are never logged, never put on a command line, never returned by API.
Generation is create-if-missing: existing secrets are NEVER regenerated
(rotating encryption.key would orphan every stored stream key).
"""
import os, secrets as _secrets, base64, logging

log = logging.getLogger("streamvault.secrets")

def _use_dpapi() -> bool:
    if os.environ.get("STREAMVAULT_SECRET_DPAPI", "1") == "0": return False
    import sys
    return sys.platform.startswith("win")

# --------------------------------------------------------------- DPAPI (ctypes, no pywin32 needed)
def dpapi_protect(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes
    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
    crypt32 = ctypes.windll.crypt32
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    plain = BLOB(len(data), buf)
    out = BLOB()
    CRYPTPROTECT_UI_FORBIDDEN = 0x01
    CRYPTPROTECT_LOCAL_MACHINE = 0x04
    if not crypt32.CryptProtectData(ctypes.byref(plain), None, None, None, None,
                                    CRYPTPROTECT_UI_FORBIDDEN | CRYPTPROTECT_LOCAL_MACHINE,
                                    ctypes.byref(out)):
        raise OSError(f"CryptProtectData failed (GetLastError={ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)

def dpapi_unprotect(blob: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes
    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
    crypt32 = ctypes.windll.crypt32
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    inp = BLOB(len(blob), buf)
    out = BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError(f"CryptUnprotectData failed (GetLastError={ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)

# --------------------------------------------------------------- store
class LocalSecretStore:
    FILES = {"app_secret": "app_secret.key", "encryption_key": "encryption.key", "local_auth": "local_auth.key"}

    def __init__(self, secrets_dir: str):
        self.dir = secrets_dir
        os.makedirs(self.dir, exist_ok=True)

    def _path(self, kind: str) -> str: return os.path.join(self.dir, self.FILES[kind])

    def _generate(self, kind: str) -> str:
        if kind == "encryption_key":
            from cryptography.fernet import Fernet
            return Fernet.generate_key().decode()
        return _secrets.token_hex(48)

    def _write(self, kind: str, value: str) -> None:
        path = self._path(kind)
        raw = value.encode()
        if _use_dpapi():
            try:
                blob = base64.b64encode(dpapi_protect(raw)).decode()
                payload = "dpapi1:" + blob
            except Exception as e:
                log.warning("DPAPI protect unavailable (%s); storing secret file relying on ACLs only", e)
                payload = value
        else:
            payload = value
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f: f.write(payload)
        os.replace(tmp, path)

    def _read(self, kind: str) -> str:
        with open(self._path(kind), encoding="utf-8") as f: payload = f.read().strip()
        if payload.startswith("dpapi1:"):
            return dpapi_unprotect(base64.b64decode(payload[len("dpapi1:"):])).decode()
        return payload

    def load_or_create(self, kind: str) -> str:
        if kind not in self.FILES: raise ValueError(f"unknown secret kind {kind}")
        if os.path.exists(self._path(kind)):
            return self._read(kind)
        value = self._generate(kind)
        self._write(kind, value)
        return value

    def load_all(self) -> dict:
        return {k: self.load_or_create(k) for k in self.FILES}
