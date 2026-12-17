import hashlib
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from ..core.database import get_db
from ..core.security import decode_token
from ..models import User

def get_current_user(request: Request, db: Session = Depends(get_db)):
    auth = request.headers.get("Authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else request.query_params.get("token", "")
    if not token: raise HTTPException(401, "authentication required")
    try: payload = decode_token(token)
    except Exception: raise HTTPException(401, "invalid or expired token")
    user = db.get(User, payload.get("sub"))
    if not user or not user.is_active: raise HTTPException(401, "user not found or disabled")
    return user

def now_str(): 
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)

def sha256_hex(s: str) -> str: return hashlib.sha256(s.encode()).hexdigest()
