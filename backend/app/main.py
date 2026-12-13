"""FastAPI application entry point for NEXUS AI."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import (
    Settings,
    enforce_deployment_auth_guard,
    ensure_storage_dirs,
    settings as default_settings,
)
from app.database import Base, create_engine_and_session, get_db
from app.models import Provider, User, UserSettings
from app.providers.registry import provider_registry
from app.routers import auth, chat, health, images, providers, settings as settings_router
from app.security.auth import DEFAULT_USER_ID
from app.security.sanitizer import install_log_redaction
from app.security.vault import get_vault
from app.services.key_manager import refresh_provider_summary, sync_env_keys


async def seed_defaults(db: AsyncSession, app_settings: Settings) -> None:
    """Ensure workspace user, default free-first settings, providers, and env keys exist."""
    u_res = await db.execute(select(User).where(User.id == DEFAULT_USER_ID))
    user = u_res.scalar_one_or_none()
    if user is None:
        db.add(User(id=DEFAULT_USER_ID, username="workspace", display_name="NEXUS Workspace", is_admin=True))
        await db.flush()

    s_res = await db.execute(select(UserSettings).where(UserSettings.user_id == DEFAULT_USER_ID))
    if s_res.scalar_one_or_none() is None:
        db.add(
            UserSettings(
                user_id=DEFAULT_USER_ID,
                theme="dark",
                default_chat_provider="gemini",
                default_chat_model="gemini-4-hydrogen",
                default_image_provider="gemini",
                default_image_model="gemini-nano-banana-3",
                stream_responses=True,
                smart_routing=True,
                warn_before_paid_generation=True,
            )
        )

    for desc in provider_registry.list_descriptors():
        p_res = await db.execute(select(Provider).where(Provider.id == desc.id))
        if p_res.scalar_one_or_none() is None:
            db.add(
                Provider(
                    id=desc.id,
                    name=desc.id,
                    display_name=desc.display_name,
                    billing_tier=desc.billing_tier,
                    status="awaiting_configuration",
                    is_enabled=True,
                    capabilities_json=json.dumps(desc.to_dict()),
                )
            )
    await db.commit()

    await sync_env_keys(db, app_settings, DEFAULT_USER_ID)
    for desc in provider_registry.list_descriptors():
        await refresh_provider_summary(db, desc.id, DEFAULT_USER_ID)


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    cfg = custom_settings or default_settings
    install_log_redaction()
    enforce_deployment_auth_guard(cfg)
    ensure_storage_dirs(cfg)
    get_vault(cfg)

    engine, session_factory = create_engine_and_session(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as db:
            await seed_defaults(db, cfg)
        yield
        await engine.dispose()

    app = FastAPI(
        title="NEXUS AI Backend",
        version="1.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = cfg

    async def _override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(providers.router)
    app.include_router(chat.router)
    app.include_router(images.router)
    app.include_router(settings_router.router)

    return app


app = create_app()
