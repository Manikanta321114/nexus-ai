"""Tests for intent classification, capability schema validation, gallery, and persistence."""

from __future__ import annotations

import io
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from PIL import Image

from app.providers.base import GeneratedImageArtifact, KeyValidationResult
from app.providers.registry import provider_registry
from app.services.intent_router import classify_and_route


def test_intent_router_and_capability_separation():
    r_chat = classify_and_route("Explain how SQLite WAL mode works")
    assert r_chat.intent == "normal_chat"
    assert r_chat.requires_paid_confirmation is False

    r_code = classify_and_route("Debug this FastAPI TypeScript async endpoint error")
    assert r_code.intent == "coding"
    assert r_code.requires_paid_confirmation is False

    r_img = classify_and_route("Generate a cinematic superhero portrait in rain")
    assert r_img.intent == "image_generation"
    assert r_img.requires_paid_confirmation is True

    r_edit = classify_and_route("Change the background to Tokyo at night", has_attached_image=True)
    assert r_edit.intent == "image_editing"
    assert r_edit.requires_paid_confirmation is True

    # Text models never advertise image generation or editing
    hydrogen = provider_registry.find_model("gemini", "gemini-4-hydrogen")
    assert hydrogen is not None
    assert hydrogen.supports_text_chat is True
    assert hydrogen.supports_image_generation is False
    assert hydrogen.supports_image_edit is False


@pytest.mark.asyncio
async def test_image_schema_validation_paid_warning_gallery_and_deletion(client: AsyncClient):
    # Paid generation without confirm_paid=True returns 402 PAID_CONFIRMATION_REQUIRED
    no_confirm = await client.post(
        "/api/images/generate",
        json={
            "provider": "gemini",
            "model": "gemini-nano-banana-3",
            "prompt": "Cyberpunk skyline",
            "confirm_paid": False,
        },
    )
    assert no_confirm.status_code == 402
    assert no_confirm.json()["detail"]["error_code"] == "PAID_CONFIRMATION_REQUIRED"

    # Reject negative_prompt on Gemini Nano Banana 3 (unsupported by schema)
    bad_neg = await client.post(
        "/api/images/generate",
        json={
            "provider": "gemini",
            "model": "gemini-nano-banana-3",
            "prompt": "Cyberpunk skyline",
            "negative_prompt": "blurry",
            "confirm_paid": True,
        },
    )
    assert bad_neg.status_code == 400
    assert bad_neg.json()["detail"]["error_code"] == "UNSUPPORTED_PARAMETER"

    # Reject 2K on gemini-3.1-flash-lite-image (1K only)
    bad_res = await client.post(
        "/api/images/generate",
        json={
            "provider": "gemini",
            "model": "gemini-3.1-flash-lite-image",
            "prompt": "Cyberpunk skyline",
            "resolution": "2K",
            "confirm_paid": True,
        },
    )
    assert bad_res.status_code == 400

    # Reject editing on text-to-image-only HF FLUX.1-schnell
    png_buf = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(png_buf, format="PNG")
    up = await client.post(
        "/api/images/upload",
        files={"file": ("ref.png", png_buf.getvalue(), "image/png")},
        data={"consent_acknowledged": "true"},
    )
    assert up.status_code == 201
    upload_id = up.json()["image"]["id"]

    bad_edit = await client.post(
        "/api/images/edit",
        json={
            "provider": "huggingface",
            "model": "black-forest-labs/FLUX.1-schnell",
            "prompt": "Turn into neon",
            "reference_upload_ids": [upload_id],
            "confirm_paid": True,
        },
    )
    assert bad_edit.status_code == 400
    assert bad_edit.json()["detail"]["error_code"] == "UNSUPPORTED_OPERATION"

    # Valid edit flow through Gemini Nano Banana 3 adapter -> gallery -> download -> delete
    adapter = provider_registry.get("gemini")
    with patch.object(
        adapter,
        "validate_key",
        new=AsyncMock(return_value=KeyValidationResult(status="valid", detail="OK", accessible_models=["gemini-nano-banana-3"])),
    ):
        await client.post("/api/keys", json={"provider": "gemini", "label": "Studio Key", "api_key": "AIzaSyStudioKeyValid1234567890", "priority": 1})

    out_buf = io.BytesIO()
    Image.new("RGB", (128, 128), (90, 120, 250)).save(out_buf, format="PNG")
    with patch.object(
        adapter,
        "edit_image",
        new=AsyncMock(return_value=[GeneratedImageArtifact(image_bytes=out_buf.getvalue(), mime_type="image/png", input_tokens=50, output_tokens=1120, usage_source="provider_reported")]),
    ):
        edit_ok = await client.post(
            "/api/images/edit",
            json={
                "provider": "gemini",
                "model": "gemini-nano-banana-3",
                "prompt": "Add cinematic studio rim light",
                "reference_upload_ids": [upload_id],
                "aspect_ratio": "1:1",
                "resolution": "1K",
                "confirm_paid": True,
            },
        )
        assert edit_ok.status_code == 201
        gen_img = edit_ok.json()["images"][0]

    gal = await client.get("/api/images/gallery?kind=generated")
    assert gal.status_code == 200
    assert any(i["id"] == gen_img["id"] for i in gal.json()["items"])

    dl = await client.get(gen_img["download_url"])
    assert dl.status_code == 200
    assert "attachment" in dl.headers.get("content-disposition", "")

    del_gen = await client.delete(f"/api/images/generated/{gen_img['id']}")
    assert del_gen.status_code == 200

    # Usage dashboard checks local + provider-reported separation
    usage = await client.get("/api/usage")
    assert usage.status_code == 200
    assert usage.json()["key_pool_summary"]["valid_keys"] == 1
    assert usage.json()["usage_breakdown"]["provider_reported"]["images"] >= 1
