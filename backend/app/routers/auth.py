"""Authentication routes for public/protected deployments."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.database import get_db
from app.models import User
from app.security.auth import (
    DEFAULT_USER_ID,
    SESSION_COOKIE_NAME,
    create_session_token,
    hash_password,
    verify_password,
    verify_session_token,
)
from app.security.rate_limit import SlidingWindowRateLimiter, client_rate_key


router = APIRouter(prefix="/api/auth", tags=["auth"])
auth_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)


def _should_use_secure_cookie(request: Request, cfg: Settings) -> bool:
    if cfg.nexus_cookie_secure == "true":
        return True
    if cfg.nexus_cookie_secure == "false":
        return False
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or forwarded == "https"


class AuthCredentialsRequest(BaseModel):
    username: str = Field(default="admin", min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)


@router.get("/status")
async def auth_status(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    result = await db.execute(select(User).where(User.id == DEFAULT_USER_ID))
    user = result.scalar_one_or_none()
    password_configured = bool(user and user.password_hash)

    if cfg.nexus_auth_mode == "local_dev":
        return {
            "auth_required": False,
            "authenticated": True,
            "deployment_mode": "local_dev",
            "password_configured": password_configured,
            "username": user.username if user else "workspace",
        }

    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    payload = verify_session_token(token or "", cfg)
    return {
        "auth_required": True,
        "authenticated": bool(payload),
        "deployment_mode": "password_auth",
        "password_configured": password_configured,
        "username": payload.get("usr") if payload else None,
    }


@router.post("/setup")
async def auth_setup(
    body: AuthCredentialsRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict:
    await auth_limiter.check(client_rate_key(request, "auth_setup"), limit_override=6)
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    result = await db.execute(select(User).where(User.id == DEFAULT_USER_ID))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=500, detail="Workspace user missing.")
    if user.password_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Admin password is already configured. Please sign in.",
        )

    user.username = body.username.strip()
    user.password_hash = hash_password(body.password)
    await db.commit()

    token = create_session_token(user.id, user.username, cfg)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_should_use_secure_cookie(request, cfg),
        max_age=60 * 60 * 24 * 7,
    )
    return {"authenticated": True, "username": user.username}


@router.post("/login")
async def auth_login(
    body: AuthCredentialsRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict:
    await auth_limiter.check(client_rate_key(request, "auth_login"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    result = await db.execute(select(User).where(User.username == body.username.strip()))
    user = result.scalar_one_or_none()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = create_session_token(user.id, user.username, cfg)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_should_use_secure_cookie(request, cfg),
        max_age=60 * 60 * 24 * 7,
    )
    return {"authenticated": True, "username": user.username}


@router.post("/logout")
async def auth_logout(response: Response) -> dict:
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"authenticated": False}
