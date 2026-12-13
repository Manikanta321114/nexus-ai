"""Security, authentication guard, upload sanitization, and redaction tests."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.config import Settings, enforce_deployment_auth_guard
from app.main import create_app
from app.security.sanitizer import ensure_path_within_storage, redact_secrets, validate_external_base_url
from app.security.vault import get_vault, reset_vault_cache


def test_public_bind_requires_auth_mode():
    cfg = Settings(NEXUS_HOST="0.0.0.0", NEXUS_AUTH_MODE="local_dev")
    with pytest.raises(RuntimeError, match="NEXUS_AUTH_MODE=password_auth"):
        enforce_deployment_auth_guard(cfg)

    safe_cfg = Settings(NEXUS_HOST="0.0.0.0", NEXUS_AUTH_MODE="password_auth")
    enforce_deployment_auth_guard(safe_cfg)


def test_secret_redaction_and_ssrf_guard():
    sample = "Error with AIzaSyDummySecretKey1234567890 and AQ.Ab8RN6DummySecretKey1234567890 and sk-proj-abc1234567890xyz and hf_AbCdEfGhIjKlMnOpQr"
    redacted = redact_secrets(sample)
    assert "AIzaSy" not in redacted
    assert "AQ.Ab8RN6" not in redacted
    assert "sk-proj" not in redacted
    assert "hf_AbCd" not in redacted

    with pytest.raises(ValueError):
        validate_external_base_url("http://127.0.0.1:8080/v1", allow_private=False)
    with pytest.raises(ValueError):
        validate_external_base_url("https://localhost/v1", allow_private=False)
    with pytest.raises(ValueError):
        validate_external_base_url("https://user:pass@example.com/v1", allow_private=False)
    with pytest.raises(ValueError):
        validate_external_base_url("https://[::ffff:127.0.0.1]/v1", allow_private=False)


@pytest.mark.asyncio
async def test_password_auth_lifecycle(tmp_path: Path):
    reset_vault_cache()
    db_file = tmp_path / "auth_test.db"
    cfg = Settings(
        NEXUS_HOST="0.0.0.0",
        NEXUS_AUTH_MODE="password_auth",
        NEXUS_MASTER_KEY=Fernet.generate_key().decode("utf-8"),
        NEXUS_DATABASE_URL=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        NEXUS_VAULT_DIR=str(tmp_path),
    )
    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
            st = await ac.get("/api/auth/status")
            assert st.status_code == 200
            assert st.json()["auth_required"] is True
            assert st.json()["authenticated"] is False

            # Protected routes reject unauthenticated access
            denied = await ac.get("/api/keys")
            assert denied.status_code == 401

            # Setup admin password
            setup = await ac.post("/api/auth/setup", json={"username": "nexusadmin", "password": "StrongPassword123"})
            assert setup.status_code == 200
            assert setup.json()["authenticated"] is True

            # Protected route now works via session cookie
            allowed = await ac.get("/api/keys")
            assert allowed.status_code == 200

            # Logout clears access
            await ac.post("/api/auth/logout")
            denied_again = await ac.get("/api/keys")
            assert denied_again.status_code == 401
    reset_vault_cache()


@pytest.mark.asyncio
async def test_upload_validation_and_exif_stripping(client: AsyncClient):
    # Requires consent
    img = Image.new("RGB", (64, 64), color=(30, 144, 255))
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "SecretCameraBrand"  # Make tag
    img.save(buf, format="JPEG", exif=exif)
    jpeg_bytes = buf.getvalue()

    no_consent = await client.post(
        "/api/images/upload",
        files={"file": ("photo.jpg", jpeg_bytes, "image/jpeg")},
        data={"consent_acknowledged": "false"},
    )
    assert no_consent.status_code == 400

    # Reject bad extension / polyglot content
    bad_ext = await client.post(
        "/api/images/upload",
        files={"file": ("script.exe", b"MZ-not-an-image", "application/octet-stream")},
        data={"consent_acknowledged": "true"},
    )
    assert bad_ext.status_code == 400

    # Valid upload strips EXIF
    ok = await client.post(
        "/api/images/upload",
        files={"file": ("face.jpg", jpeg_bytes, "image/jpeg")},
        data={"consent_acknowledged": "true"},
    )
    assert ok.status_code == 201
    up_data = ok.json()["image"]
    assert up_data["exif_stripped"] is True

    # Fetch stored file and confirm EXIF was stripped
    served = await client.get(up_data["url"])
    assert served.status_code == 200
    with Image.open(io.BytesIO(served.content)) as saved_img:
        assert len(saved_img.getexif()) == 0


def test_vault_singleton_caching_and_storage_containment(tmp_path: Path):
    reset_vault_cache()
    db_file = tmp_path / "vault_cache.db"
    cfg_a = Settings(
        NEXUS_MASTER_KEY=Fernet.generate_key().decode("utf-8"),
        NEXUS_DATABASE_URL=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        NEXUS_VAULT_DIR=str(tmp_path),
    )
    cfg_b = Settings(
        NEXUS_MASTER_KEY=cfg_a.nexus_master_key,
        NEXUS_DATABASE_URL=cfg_a.database_url,
        NEXUS_VAULT_DIR=str(tmp_path),
    )
    v1 = get_vault(cfg_a)
    v2 = get_vault(cfg_b)
    assert v1 is v2

    inside = tmp_path / "generated" / "ok.png"
    outside = tmp_path.parent / "outside_secret.txt"
    assert ensure_path_within_storage(inside, tmp_path) == inside.resolve()
    with pytest.raises(ValueError):
        ensure_path_within_storage(outside, tmp_path)
    reset_vault_cache()


@pytest.mark.asyncio
async def test_auth_login_rate_limiting_and_https_cookie(tmp_path: Path):
    from app.routers.auth import auth_limiter

    reset_vault_cache()
    auth_limiter.reset()
    db_file = tmp_path / "rate_test.db"
    cfg = Settings(
        NEXUS_HOST="0.0.0.0",
        NEXUS_AUTH_MODE="password_auth",
        NEXUS_MASTER_KEY=Fernet.generate_key().decode("utf-8"),
        NEXUS_DATABASE_URL=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        NEXUS_VAULT_DIR=str(tmp_path),
    )
    app = create_app(cfg)
    try:
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as ac:
                setup = await ac.post(
                    "/api/auth/setup",
                    json={"username": "admin", "password": "StrongPassword123"},
                    headers={"X-Forwarded-Proto": "https"},
                )
                assert setup.status_code == 200
                # Confirm reverse-proxy HTTPS sets Secure flag on cookie
                assert "secure" in setup.headers.get("set-cookie", "").lower()

                # Trigger 10 failed logins -> 11th returns 429 Too Many Requests
                for _ in range(10):
                    r = await ac.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword99"})
                    assert r.status_code == 401
                limited = await ac.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword99"})
                assert limited.status_code == 429
    finally:
        auth_limiter.reset()
        reset_vault_cache()


@pytest.mark.asyncio
async def test_storage_path_traversal_blocked(client: AsyncClient, isolated_settings: Settings, tmp_path: Path):
    import sqlite3

    outside_file = tmp_path.parent / f"outside_{tmp_path.name}.txt"
    outside_file.write_text("DO_NOT_READ", encoding="utf-8")
    db_file = Path(isolated_settings.active_storage_dir) / "test_nexus.db"
    try:
        conn = sqlite3.connect(str(db_file))
        conn.execute(
            "INSERT INTO generated_images (id, user_id, mode, prompt, provider, model, num_images, file_path, thumb_path, mime_type, width, height, estimated_cost_usd, status, created_at) "
            "VALUES (?, 'default_user', 'generate', 'escape', 'gemini', 'gemini-nano-banana-3', 1, ?, ?, 'image/png', 10, 10, 0.0, 'completed', '2026-12-13T10:00:00+00:00')",
            ("escape-id-1", str(outside_file), str(outside_file)),
        )
        conn.commit()
        conn.close()

        blocked_read = await client.get("/api/images/file/generated/escape-id-1")
        assert blocked_read.status_code == 403
        blocked_dl = await client.get("/api/images/download/escape-id-1")
        assert blocked_dl.status_code == 403
        blocked_del = await client.delete("/api/images/generated/escape-id-1")
        assert blocked_del.status_code == 403
        assert outside_file.exists()
    finally:
        outside_file.unlink(missing_ok=True)
