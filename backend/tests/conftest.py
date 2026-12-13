"""Shared pytest fixtures providing isolated SQLite DB and encrypted vault per test."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.security.vault import reset_vault_cache


@pytest.fixture()
def isolated_settings(tmp_path: Path) -> Settings:
    reset_vault_cache()
    db_file = tmp_path / "test_nexus.db"
    return Settings(
        NEXUS_HOST="127.0.0.1",
        NEXUS_PORT=8000,
        NEXUS_AUTH_MODE="local_dev",
        NEXUS_MASTER_KEY=Fernet.generate_key().decode("utf-8"),
        NEXUS_DATABASE_URL=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        NEXUS_VAULT_DIR=str(tmp_path),
        GEMINI_API_KEY="",
        OPENAI_API_KEY="",
        HF_TOKEN="",
    )


@pytest_asyncio.fixture()
async def client(isolated_settings: Settings):
    app = create_app(isolated_settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    reset_vault_cache()
