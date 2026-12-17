import hashlib, hmac, secrets, base64
from datetime import datetime, timedelta, timezone
import jwt
from cryptography.fernet import Fernet
from .config import settings

# --- password hashing: PBKDF2-HMAC-SHA256, stdlib only (no native bcrypt dependency) ---
def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 600_000)
    return f"pbkdf2_sha256$600000${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"

def verify_password(pw: str, stored: str) -> bool:
    try:
        _, iters, salt_b64, hash_b64 = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt_b64), int(iters))
        return hmac.compare_digest(dk, base64.b64decode(hash_b64))
    except Exception:
        return False

# --- credential encryption (stream keys, OAuth tokens) ---
# Lazy Fernet: local-runtime init (Phase 2) installs generated local keys into
# settings AFTER import; caching by key value makes the new key take effect.
_fernet_cache = {}
def _get_fernet() -> Fernet:
    key = settings.fernet_key()
    f = _fernet_cache.get(key)
    if f is None:
        f = Fernet(key.encode()); _fernet_cache.clear(); _fernet_cache[key] = f
    return f
def encrypt_secret(plain: str) -> str: return _get_fernet().encrypt(plain.encode()).decode()
def decrypt_secret(cipher: str) -> str: return _get_fernet().decrypt(cipher.encode()).decode()
def mask_secret() -> str: return "••••••••"

# --- JWT ---
def create_access_token(subject: str, role: str = "user") -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": subject, "role": role, "iat": now, "exp": now + timedelta(minutes=settings.access_token_minutes), "type": "access"}
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")

def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.secret_key, algorithms=["HS256"])

def scrub(text: str, *secrets_to_hide: str) -> str:
    out = text or ""
    for s in secrets_to_hide:
        if s: out = out.replace(s, "••••••••")
    return out
