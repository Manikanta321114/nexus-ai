"""Tests for all 10 Multi-Key Manager, Validation, Failover, and Security scenarios."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.config import Settings
from app.providers.base import ChatResult, GeneratedImageArtifact, KeyValidationResult, ProviderCallError, StreamChunk
from app.providers.registry import provider_registry
from app.security.vault import get_vault


@pytest.mark.asyncio
async def test_multi_key_lifecycle_and_zero_secret_leak(
    client: AsyncClient, isolated_settings: Settings, caplog
):
    caplog.set_level(logging.INFO)
    gemini_secret_1 = "AIzaSyTestValidGeminiKeyOne1234567890"
    gemini_secret_2 = "AIzaSyTestValidGeminiKeyTwo9876543210"
    gemini_invalid = "AIzaSyTestInvalidGeminiKey000000000000"

    adapter = provider_registry.get("gemini")

    async def fake_validate(raw_key: str, base_url=None):
        if raw_key == gemini_invalid:
            return KeyValidationResult(status="invalid", detail="Gemini API key is invalid.")
        return KeyValidationResult(
            status="valid",
            detail="Authenticated with Google Gemini API.",
            accessible_models=["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-nano-banana-3"],
            official_quota_info={"official_quota_exposed": False},
        )

    with patch.object(adapter, "validate_key", side_effect=fake_validate):
        # 1. Add valid API key
        r1 = await client.post(
            "/api/keys",
            json={"provider": "gemini", "label": "Gemini Key 1", "api_key": gemini_secret_1, "priority": 1, "validate_now": True},
        )
        assert r1.status_code == 201
        k1 = r1.json()["key"]
        assert k1["status"] == "valid"
        assert gemini_secret_1 not in r1.text

        # 2. Add invalid API key (format looks right, live check catches invalid)
        r_bad = await client.post(
            "/api/keys",
            json={"provider": "gemini", "label": "Broken Key", "api_key": gemini_invalid, "priority": 3, "validate_now": True},
        )
        assert r_bad.status_code == 201
        assert r_bad.json()["key"]["status"] == "invalid"

        # 3. Add multiple keys
        r2 = await client.post(
            "/api/keys",
            json={"provider": "gemini", "label": "Gemini Key 2", "api_key": gemini_secret_2, "priority": 2, "validate_now": True},
        )
        assert r2.status_code == 201
        k2 = r2.json()["key"]
        assert k2["status"] == "valid"

    # 4. Disable one key -> disabled key must NOT count as valid_keys in Usage Dashboard
    dis = await client.patch(f"/api/keys/{k1['id']}", json={"is_enabled": False})
    assert dis.status_code == 200
    assert dis.json()["key"]["is_enabled"] is False
    usage_disabled = await client.get("/api/usage")
    assert usage_disabled.json()["key_pool_summary"]["valid_keys"] == 1
    assert usage_disabled.json()["key_pool_summary"]["disabled_keys"] == 1

    # Duplicate fingerprint guard on PATCH replace
    dup_replace = await client.patch(f"/api/keys/{k2['id']}", json={"api_key": gemini_secret_1})
    assert dup_replace.status_code == 400

    # 5. Delete one key -> verify deleted from both SQLite and Fernet vault
    vault = get_vault(isolated_settings)
    assert vault.has_key(k2["id"]) is True
    dele = await client.delete(f"/api/keys/{k2['id']}")
    assert dele.status_code == 200
    assert vault.has_key(k2["id"]) is False

    # 10. Confirm raw keys NEVER appear in SQLite DB, HTTP responses, or logs
    db_path = Path(isolated_settings.active_storage_dir) / "test_nexus.db"
    conn = sqlite3.connect(str(db_path))
    dump_text = "\n".join(conn.iterdump())
    conn.close()
    assert gemini_secret_1 not in dump_text
    assert gemini_secret_2 not in dump_text
    assert gemini_invalid not in dump_text

    listed = await client.get("/api/keys")
    assert gemini_secret_1 not in listed.text
    for rec in caplog.records:
        assert gemini_secret_1 not in rec.getMessage()
        assert gemini_secret_2 not in rec.getMessage()


@pytest.mark.asyncio
async def test_failover_rate_limit_quota_exhaustion_and_hot_reload(client: AsyncClient):
    k1_secret = "AIzaSyFailoverKeyPrimary1111111111111"
    k2_secret = "AIzaSyFailoverKeyBackup22222222222222"
    k3_secret = "AIzaSyHotAddedRecovery333333333333333"
    adapter = provider_registry.get("gemini")

    with patch.object(
        adapter,
        "validate_key",
        new=AsyncMock(
            return_value=KeyValidationResult(
                status="valid",
                detail="Valid",
                accessible_models=["gemini-4-hydrogen", "gemini-nano-banana-3"],
            )
        ),
    ):
        a1 = (await client.post("/api/keys", json={"provider": "gemini", "label": "Primary", "api_key": k1_secret, "priority": 1})).json()["key"]
        a2 = (await client.post("/api/keys", json={"provider": "gemini", "label": "Backup", "api_key": k2_secret, "priority": 2})).json()["key"]

    # 7 & 8. Simulate Key 1 hitting quota_exhausted -> automatic failover to Key 2 succeeds
    async def chat_with_failover(api_key: str, model_id: str, messages, **kwargs):
        if api_key == k1_secret:
            raise ProviderCallError(
                "QUOTA_EXHAUSTED",
                "Quota exceeded for key 1",
                http_status=429,
                failover_eligible=True,
                key_status_update="quota_exhausted",
                account_level_exhaustion=True,
            )
        return ChatResult(text="Failover response succeeded!", input_tokens=12, output_tokens=8, usage_source="provider_reported")

    with patch.object(adapter, "chat_complete", side_effect=chat_with_failover):
        res = await client.post(
            "/api/chat",
            json={"message": "Hello world", "provider": "gemini", "model": "gemini-4-hydrogen", "mode": "chat"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["message"]["content"] == "Failover response succeeded!"
        assert body["routing"]["key_label"] == "Backup"

    # 6. Simulate Key 2 ALSO hitting rate limit with Retry-After -> all keys exhausted/cooling down
    async def chat_rate_limit(api_key: str, model_id: str, messages, **kwargs):
        raise ProviderCallError(
            "RATE_LIMITED",
            "Rate limit hit",
            http_status=429,
            retryable=False,
            failover_eligible=True,
            retry_after_seconds=45,
            key_status_update="rate_limited",
        )

    with patch.object(adapter, "chat_complete", side_effect=chat_rate_limit):
        fail_res = await client.post(
            "/api/chat",
            json={"message": "Trigger rate limit", "provider": "gemini", "model": "gemini-4-hydrogen", "mode": "chat"},
        )
        assert fail_res.status_code == 429

    # Subsequent immediate request while Key 1 is quota_exhausted and Key 2 is cooling down must block cleanly
    blocked = await client.post(
        "/api/chat",
        json={"message": "While cooling", "provider": "gemini", "model": "gemini-4-hydrogen", "mode": "chat"},
    )
    assert blocked.status_code == 429

    # Force Key 2 to quota_exhausted as well to verify exact exhausted message
    async def force_exhaust(api_key: str, model_id: str, messages, **kwargs):
        raise ProviderCallError(
            "QUOTA_EXHAUSTED",
            "Exhausted",
            http_status=429,
            failover_eligible=True,
            key_status_update="quota_exhausted",
        )

    # Re-validate Key 2 quickly as valid then exhaust it
    with patch.object(
        adapter,
        "validate_key",
        new=AsyncMock(return_value=KeyValidationResult(status="valid", detail="Valid", accessible_models=["gemini-4-hydrogen"])),
    ):
        await client.post(f"/api/keys/{a2['id']}/validate")

    with patch.object(adapter, "chat_complete", side_effect=force_exhaust):
        ex1 = await client.post("/api/chat", json={"message": "Exhaust all", "provider": "gemini", "model": "gemini-4-hydrogen", "mode": "chat"})
        assert ex1.status_code == 429
        assert ex1.json()["detail"]["error_code"] == "ALL_KEYS_EXHAUSTED"
        assert ex1.json()["detail"]["message"] == "Your available API quota has been exhausted."
        assert ex1.json()["detail"]["action"] == "ADD_NEW_API_KEY"

    # 9. Add a new valid key WITHOUT restarting -> immediate retry succeeds
    with patch.object(
        adapter,
        "validate_key",
        new=AsyncMock(
            return_value=KeyValidationResult(
                status="valid",
                detail="Valid",
                accessible_models=["gemini-4-hydrogen", "gemini-nano-banana-3"],
            )
        ),
    ):
        r3 = await client.post(
            "/api/keys",
            json={"provider": "gemini", "label": "Recovery Key", "api_key": k3_secret, "priority": 1},
        )
        assert r3.status_code == 201
        assert r3.json()["key"]["status"] == "valid"

    with patch.object(
        adapter,
        "chat_complete",
        new=AsyncMock(return_value=ChatResult(text="Recovered without restart!", input_tokens=5, output_tokens=5, usage_source="provider_reported")),
    ):
        rec_res = await client.post(
            "/api/chat",
            json={"message": "Retry now", "provider": "gemini", "model": "gemini-4-hydrogen", "mode": "chat"},
        )
        assert rec_res.status_code == 200
        assert rec_res.json()["message"]["content"] == "Recovered without restart!"


@pytest.mark.asyncio
async def test_image_timeout_does_not_duplicate_and_same_org_exhaustion_propagates(client: AsyncClient):
    o1 = "sk-proj-OpenAIOrgSharedOne1111111111111111"
    o2 = "sk-proj-OpenAIOrgSharedTwo2222222222222222"
    adapter = provider_registry.get("openai")

    with patch.object(
        adapter,
        "validate_key",
        new=AsyncMock(
            return_value=KeyValidationResult(
                status="valid",
                detail="Valid",
                accessible_models=["gpt-image-2.6-flare", "gpt-6-luna"],
                account_group="openai_org:org_shared_123",
            )
        ),
    ):
        k1 = (await client.post("/api/keys", json={"provider": "openai", "label": "Org Key 1", "api_key": o1, "priority": 1})).json()["key"]
        k2 = (await client.post("/api/keys", json={"provider": "openai", "label": "Org Key 2", "api_key": o2, "priority": 2})).json()["key"]

    # Image generation timeout AFTER dispatch must NOT failover/duplicate to k2
    call_count = 0

    async def timeout_gen(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        raise ProviderCallError(
            "GENERATION_TIMEOUT_UNCERTAIN",
            "Image request timed out waiting for OpenAI.",
            http_status=504,
            retryable=False,
            failover_eligible=False,
            uncertain_after_dispatch=True,
        )

    with patch.object(adapter, "generate_image", side_effect=timeout_gen):
        t_res = await client.post(
            "/api/images/generate",
            json={
                "provider": "openai",
                "model": "gpt-image-2.6-flare",
                "prompt": "Futuristic nebula",
                "confirm_paid": True,
            },
        )
        assert t_res.status_code == 504
        assert call_count == 1  # Strictly 1 call, zero duplicate risk!

    # Same-org account exhaustion on k1 must also mark sibling k2 quota_exhausted
    async def org_exhaust(*args, **kwargs):
        raise ProviderCallError(
            "QUOTA_EXHAUSTED",
            "OpenAI account credits exhausted.",
            http_status=429,
            failover_eligible=True,
            key_status_update="quota_exhausted",
            account_level_exhaustion=True,
        )

    with patch.object(adapter, "chat_complete", side_effect=org_exhaust):
        ex = await client.post(
            "/api/chat",
            json={"message": "Hello", "provider": "openai", "model": "gpt-6-luna", "mode": "chat"},
        )
        assert ex.status_code == 429

    keys_after = {k["id"]: k for k in (await client.get("/api/keys?provider=openai")).json()["keys"]}
    assert keys_after[k1["id"]]["status"] == "quota_exhausted"
    assert keys_after[k2["id"]]["status"] == "quota_exhausted"


@pytest.mark.asyncio
async def test_sse_stream_failover_and_sibling_exhaustion_propagation(client: AsyncClient):
    k1 = "AIzaSyStreamPrimaryKey1111111111111111"
    k2 = "AIzaSyStreamBackupKey22222222222222222"
    adapter = provider_registry.get("gemini")

    with patch.object(
        adapter,
        "validate_key",
        new=AsyncMock(
            return_value=KeyValidationResult(
                status="valid",
                detail="Valid",
                accessible_models=["gemini-4-hydrogen"],
                account_group="gemini_proj_shared",
            )
        ),
    ):
        a1 = (await client.post("/api/keys", json={"provider": "gemini", "label": "Stream 1", "api_key": k1, "priority": 1})).json()["key"]
        a2 = (await client.post("/api/keys", json={"provider": "gemini", "label": "Stream 2", "api_key": k2, "priority": 2})).json()["key"]

    async def stream_failover(api_key: str, model_id: str, messages, **kwargs):
        if api_key == k1:
            raise ProviderCallError(
                "RATE_LIMITED",
                "Rate limited before first byte",
                http_status=429,
                failover_eligible=True,
                retry_after_seconds=30,
                key_status_update="rate_limited",
            )
        yield StreamChunk(delta_text="Hello ")
        yield StreamChunk(delta_text="stream!", done=True, input_tokens=10, output_tokens=2, usage_source="provider_reported")

    with patch.object(adapter, "chat_stream", side_effect=stream_failover):
        res = await client.post(
            "/api/chat/stream",
            json={"message": "Say hello stream", "provider": "gemini", "model": "gemini-4-hydrogen", "mode": "chat"},
        )
        assert res.status_code == 200
        assert "Hello " in res.text
        assert "stream!" in res.text
        assert "event: done" in res.text

    # Now exhaust a2 with account_level_exhaustion=True -> must also exhaust sibling with matching account_group
    async def stream_exhaust(*args, **kwargs):
        if False:
            yield StreamChunk()
        raise ProviderCallError(
            "QUOTA_EXHAUSTED",
            "Project billing quota exhausted.",
            http_status=429,
            failover_eligible=True,
            key_status_update="quota_exhausted",
            account_level_exhaustion=True,
        )

    with patch.object(adapter, "chat_stream", side_effect=stream_exhaust):
        res_ex = await client.post(
            "/api/chat/stream",
            json={"message": "Exhaust org in stream", "provider": "gemini", "model": "gemini-4-hydrogen", "mode": "chat"},
        )
        assert res_ex.status_code == 200
        assert "event: error" in res_ex.text

    after = {k["id"]: k for k in (await client.get("/api/keys?provider=gemini")).json()["keys"]}
    assert after[a1["id"]]["status"] == "quota_exhausted"
    assert after[a2["id"]]["status"] == "quota_exhausted"
