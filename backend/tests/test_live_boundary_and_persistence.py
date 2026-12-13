"""Persistence across restart and real-endpoint invalid-key boundary tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.security.vault import reset_vault_cache


@pytest.mark.asyncio
async def test_persistence_across_app_restart(tmp_path: Path):
    db_file = tmp_path / "persist.db"
    master = Fernet.generate_key().decode("utf-8")

    cfg1 = Settings(
        NEXUS_HOST="127.0.0.1",
        NEXUS_AUTH_MODE="local_dev",
        NEXUS_MASTER_KEY=master,
        NEXUS_DATABASE_URL=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        NEXUS_VAULT_DIR=str(tmp_path),
    )
    app1 = create_app(cfg1)
    async with app1.router.lifespan_context(app1):
        async with AsyncClient(transport=ASGITransport(app=app1), base_url="http://testserver") as ac1:
            conv_res = await ac1.post("/api/conversations", json={"title": "Persistent Thread"})
            assert conv_res.status_code == 201
            conv_id = conv_res.json()["conversation"]["id"]

            await ac1.put("/api/settings", json={"theme": "light", "warn_before_paid_generation": False})

            add_k = await ac1.post(
                "/api/keys",
                json={
                    "provider": "gemini",
                    "label": "Persisted Key",
                    "api_key": "AIzaSyPersistTestKey1234567890123456",
                    "priority": 1,
                    "validate_now": False,
                },
            )
            assert add_k.status_code == 201
            key_id = add_k.json()["key"]["id"]

    reset_vault_cache()

    # Boot brand-new FastAPI app instance against same DB & vault
    cfg2 = Settings(
        NEXUS_HOST="127.0.0.1",
        NEXUS_AUTH_MODE="local_dev",
        NEXUS_MASTER_KEY=master,
        NEXUS_DATABASE_URL=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        NEXUS_VAULT_DIR=str(tmp_path),
    )
    app2 = create_app(cfg2)
    async with app2.router.lifespan_context(app2):
        async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://testserver") as ac2:
            convs = await ac2.get("/api/conversations")
            assert any(c["id"] == conv_id and c["title"] == "Persistent Thread" for c in convs.json()["conversations"])

            st = await ac2.get("/api/settings")
            assert st.json()["settings"]["theme"] == "light"
            assert st.json()["settings"]["warn_before_paid_generation"] is False

            keys = await ac2.get("/api/keys")
            assert any(k["id"] == key_id and k["label"] == "Persisted Key" for k in keys.json()["keys"])
    reset_vault_cache()


@pytest.mark.asyncio
async def test_format_and_live_invalid_key_detection(client: AsyncClient):
    # Format rejection (too short / missing prefix)
    bad_fmt = await client.post(
        "/api/keys/validate",
        json={"provider": "openai", "api_key": "not-an-openai-key-1234567890"},
    )
    assert bad_fmt.status_code == 200
    assert bad_fmt.json()["status"] == "invalid"

    # Real HTTP validation against live Gemini API with an intentionally fake key
    live_bad = await client.post(
        "/api/keys/validate",
        json={"provider": "gemini", "api_key": "AIzaSyFakeInvalidKeyForUnitTest0000000000"},
    )
    assert live_bad.status_code == 200
    # Must NEVER falsely return valid; returns invalid (or provider_unavailable if offline)
    assert live_bad.json()["status"] in ("invalid", "provider_unavailable")
