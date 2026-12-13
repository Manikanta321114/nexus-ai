"""Health endpoint reporting DB, storage, and deployment security status."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.database import get_db
from app.security.vault import get_vault


router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
async def health_check(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    await db.execute(text("SELECT 1"))
    vault = get_vault(cfg)
    return {
        "status": "ok",
        "app": "NEXUS AI",
        "database": "sqlite_wal_ready",
        "auth_mode": cfg.nexus_auth_mode,
        "master_key_protection": vault.master_key_protection_mode(),
        "storage_ready": cfg.active_storage_dir.exists(),
    }
