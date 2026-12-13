"""User settings and local disk storage endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.database import get_db
from app.models import User, UserSettings
from app.security.auth import get_current_user
from app.services.usage_service import build_storage_stats


router = APIRouter(prefix="/api", tags=["settings_and_storage"])


class UpdateSettingsRequest(BaseModel):
    theme: str | None = Field(default=None, pattern="^(dark|light)$")
    default_chat_provider: str | None = Field(default=None, max_length=64)
    default_chat_model: str | None = Field(default=None, max_length=160)
    default_image_provider: str | None = Field(default=None, max_length=64)
    default_image_model: str | None = Field(default=None, max_length=160)
    stream_responses: bool | None = None
    smart_routing: bool | None = None
    warn_before_paid_generation: bool | None = None


def _serialize_settings(s: UserSettings) -> dict[str, Any]:
    return {
        "theme": s.theme,
        "default_chat_provider": s.default_chat_provider,
        "default_chat_model": s.default_chat_model,
        "default_image_provider": s.default_image_provider,
        "default_image_model": s.default_image_model,
        "stream_responses": s.stream_responses,
        "smart_routing": s.smart_routing,
        "warn_before_paid_generation": s.warn_before_paid_generation,
        "updated_at": s.updated_at.isoformat(),
    }


@router.get("/settings")
async def get_settings_endpoint(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(select(UserSettings).where(UserSettings.user_id == user.id))
    s = res.scalar_one_or_none()
    if s is None:
        s = UserSettings(user_id=user.id)
        db.add(s)
        await db.commit()
        await db.refresh(s)
    return {"settings": _serialize_settings(s)}


@router.put("/settings")
async def update_settings_endpoint(
    body: UpdateSettingsRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(select(UserSettings).where(UserSettings.user_id == user.id))
    s = res.scalar_one_or_none()
    if s is None:
        s = UserSettings(user_id=user.id)
        db.add(s)
    for field in (
        "theme",
        "default_chat_provider",
        "default_chat_model",
        "default_image_provider",
        "default_image_model",
        "stream_responses",
        "smart_routing",
        "warn_before_paid_generation",
    ):
        val = getattr(body, field)
        if val is not None:
            setattr(s, field, val)
    await db.commit()
    await db.refresh(s)
    return {"settings": _serialize_settings(s)}


@router.get("/storage")
async def get_storage_endpoint(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    return await build_storage_stats(db, user.id, cfg)
