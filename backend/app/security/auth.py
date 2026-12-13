"""Authentication helpers and pre-deployment auth enforcement."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.database import get_db
from app.models import User
from app.security.vault import get_vault


SESSION_COOKIE_NAME = "nexus_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days
DEFAULT_USER_ID = "default_user"


def hash_password(password: str) -> str:
    """Hash password with Python stdlib scrypt + random 16-byte salt."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(derived).decode()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Verify scrypt password hash in constant time."""
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    try:
        _, salt_b64, hash_b64 = stored_hash.split("$", 2)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def create_session_token(user_id: str, username: str, app_settings: Settings | None = None) -> str:
    """Create HMAC-SHA256 signed session token."""
    vault = get_vault(app_settings)
    payload = {
        "uid": user_id,
        "usr": username,
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("utf-8")
    sig = hmac.new(vault.session_signing_secret(), encoded.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def verify_session_token(token: str, app_settings: Settings | None = None) -> dict[str, Any] | None:
    """Verify HMAC signature and expiry of a session token."""
    if not token or "." not in token:
        return None
    try:
        encoded, sig = token.rsplit(".", 1)
        vault = get_vault(app_settings)
        expected_sig = hmac.new(
            vault.session_signing_secret(), encoded.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        payload = json.loads(base64.urlsafe_b64decode(encoded.encode("utf-8")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _extract_token_from_request(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return request.cookies.get(SESSION_COOKIE_NAME)


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> User:
    """Authenticate caller in password_auth mode, or resolve local workspace user in local_dev."""
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    if cfg.nexus_auth_mode == "local_dev":
        result = await db.execute(select(User).where(User.id == DEFAULT_USER_ID))
        user = result.scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=500, detail="Default workspace user is not initialized.")
        return user

    token = _extract_token_from_request(request)
    payload = verify_session_token(token or "", cfg)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in before accessing NEXUS AI.",
        )
    result = await db.execute(select(User).where(User.id == payload["uid"]))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is no longer valid. Please sign in again.",
        )
    return user
