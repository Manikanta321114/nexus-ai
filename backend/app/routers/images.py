"""Image upload, generation, editing, gallery, download, deletion, and capability test endpoints."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.database import get_db
from app.models import GeneratedImage, ProviderApiKey, UploadedImage, User
from app.providers.base import ProviderCallError
from app.providers.registry import provider_registry
from app.security.auth import get_current_user
from app.security.rate_limit import SlidingWindowRateLimiter, client_rate_key
from app.security.sanitizer import ensure_path_within_storage, redact_secrets
from app.security.uploads import save_sanitized_upload
from app.services.image_service import (
    STYLE_PRESETS,
    build_cost_estimate_payload,
    execute_image_studio_operation,
)
from app.services.key_manager import execute_with_failover, validate_key_row


router = APIRouter(prefix="/api", tags=["images_and_capability_test"])
image_limiter = SlidingWindowRateLimiter(max_requests=25, window_seconds=60)


class EstimateCostRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    model: str = Field(..., min_length=1, max_length=160)
    resolution: str | None = Field(default=None, max_length=32)
    quality: str | None = Field(default=None, max_length=32)
    num_images: int = Field(default=1, ge=1, le=4)


class GenerateImageRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    model: str = Field(..., min_length=1, max_length=160)
    prompt: str = Field(..., min_length=1, max_length=4000)
    negative_prompt: str | None = Field(default=None, max_length=1500)
    style_preset: str | None = Field(default="none", max_length=64)
    aspect_ratio: str | None = Field(default=None, max_length=24)
    resolution: str | None = Field(default=None, max_length=32)
    size: str | None = Field(default=None, max_length=32)
    quality: str | None = Field(default=None, max_length=32)
    thinking_level: str | None = Field(default=None, max_length=32)
    background: str | None = Field(default=None, max_length=32)
    num_images: int = Field(default=1, ge=1, le=4)
    reference_upload_ids: list[str] = Field(default_factory=list, max_length=14)
    confirm_paid: bool = False
    conversation_id: str | None = Field(default=None, max_length=64)


class EditImageRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    model: str = Field(..., min_length=1, max_length=160)
    prompt: str = Field(..., min_length=1, max_length=4000)
    reference_upload_ids: list[str] = Field(..., min_length=1, max_length=14)
    negative_prompt: str | None = Field(default=None, max_length=1500)
    style_preset: str | None = Field(default="none", max_length=64)
    aspect_ratio: str | None = Field(default=None, max_length=24)
    resolution: str | None = Field(default=None, max_length=32)
    size: str | None = Field(default=None, max_length=32)
    quality: str | None = Field(default=None, max_length=32)
    thinking_level: str | None = Field(default=None, max_length=32)
    background: str | None = Field(default=None, max_length=32)
    num_images: int = Field(default=1, ge=1, le=4)
    confirm_paid: bool = False
    conversation_id: str | None = Field(default=None, max_length=64)


class CapabilityTestRunRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    model_id: str = Field(..., min_length=1, max_length=160)
    test_type: str = Field(..., pattern="^(auth|text_chat|image_generate|image_edit)$")
    prompt: str = Field(
        default="Minimalist glass cube floating above dark basalt rock, studio lighting",
        min_length=1,
        max_length=1000,
    )
    source_upload_id: str | None = Field(default=None, max_length=64)
    confirm_paid: bool = False


def _serialize_generated(rec: GeneratedImage) -> dict[str, Any]:
    meta = {}
    if rec.metadata_json:
        try:
            meta = json.loads(rec.metadata_json)
        except Exception:
            meta = {}
    return {
        "id": rec.id,
        "kind": "generated",
        "mode": rec.mode,
        "prompt": rec.prompt,
        "negative_prompt": rec.negative_prompt,
        "style_preset": rec.style_preset,
        "provider": rec.provider,
        "model": rec.model,
        "aspect_ratio": rec.aspect_ratio,
        "resolution": rec.resolution,
        "size": rec.size,
        "quality": rec.quality,
        "width": rec.width,
        "height": rec.height,
        "mime_type": rec.mime_type,
        "estimated_cost_usd": rec.estimated_cost_usd,
        "source_upload_id": rec.source_upload_id,
        "url": f"/api/images/file/generated/{rec.id}",
        "thumb_url": f"/api/images/file/thumb_generated/{rec.id}",
        "download_url": f"/api/images/download/{rec.id}",
        "metadata": meta,
        "created_at": rec.created_at.isoformat(),
    }


def _serialize_uploaded(up: UploadedImage) -> dict[str, Any]:
    return {
        "id": up.id,
        "kind": "uploaded",
        "original_filename": up.original_filename,
        "mime_type": up.mime_type,
        "size_bytes": up.size_bytes,
        "width": up.width,
        "height": up.height,
        "exif_stripped": up.exif_stripped,
        "consent_acknowledged": up.consent_acknowledged,
        "url": f"/api/images/file/uploaded/{up.id}",
        "thumb_url": f"/api/images/file/thumb_uploaded/{up.id}",
        "created_at": up.created_at.isoformat(),
    }


@router.get("/images/styles")
async def list_styles() -> dict[str, Any]:
    return {
        "styles": [
            {"id": k, "label": k.replace("_", " ").title(), "prompt_cue": v}
            for k, v in STYLE_PRESETS.items()
        ]
    }


@router.post("/images/estimate-cost")
async def estimate_cost(
    body: EstimateCostRequest,
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    if not provider_registry.has(body.provider):
        raise HTTPException(status_code=400, detail=f"Unknown provider '{body.provider}'.")
    m = provider_registry.find_model(body.provider, body.model)
    if m is None:
        raise HTTPException(status_code=404, detail=f"Model '{body.model}' not found for '{body.provider}'.")
    return build_cost_estimate_payload(
        m, resolution=body.resolution, quality=body.quality, num_images=body.num_images
    )


@router.post("/images/upload", status_code=status.HTTP_201_CREATED)
async def upload_reference_image(
    request: Request,
    file: UploadFile = File(...),
    consent_acknowledged: bool = Form(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await image_limiter.check(client_rate_key(request, "upload"))
    if not consent_acknowledged:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "CONSENT_REQUIRED",
                "message": "Please confirm you have permission/consent to upload and process this photo.",
            },
        )
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    sanitized = await save_sanitized_upload(
        file, cfg.active_uploads_dir, cfg.active_thumbs_dir, cfg.max_upload_bytes
    )
    up = UploadedImage(
        id=sanitized.image_id,
        user_id=user.id,
        original_filename=sanitized.original_filename,
        stored_filename=sanitized.stored_filename,
        file_path=str(sanitized.file_path),
        thumb_path=str(sanitized.thumb_path),
        mime_type=sanitized.mime_type,
        size_bytes=sanitized.size_bytes,
        width=sanitized.width,
        height=sanitized.height,
        sha256=sanitized.sha256,
        exif_stripped=True,
        consent_acknowledged=True,
    )
    db.add(up)
    await db.commit()
    await db.refresh(up)
    return {"image": _serialize_uploaded(up)}


@router.post("/images/generate", status_code=status.HTTP_201_CREATED)
async def generate_image_endpoint(
    body: GenerateImageRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await image_limiter.check(client_rate_key(request, "img_gen"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    recs = await execute_image_studio_operation(
        db,
        user=user,
        provider=body.provider,
        model_id=body.model,
        prompt=body.prompt,
        is_edit=False,
        reference_upload_ids=body.reference_upload_ids,
        negative_prompt=body.negative_prompt,
        style_preset=body.style_preset,
        aspect_ratio=body.aspect_ratio,
        resolution=body.resolution,
        size=body.size,
        quality=body.quality,
        thinking_level=body.thinking_level,
        background=body.background,
        num_images=body.num_images,
        confirm_paid=body.confirm_paid,
        conversation_id=body.conversation_id,
        app_settings=cfg,
    )
    return {"images": [_serialize_generated(r) for r in recs]}


@router.post("/images/edit", status_code=status.HTTP_201_CREATED)
async def edit_image_endpoint(
    body: EditImageRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await image_limiter.check(client_rate_key(request, "img_edit"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    recs = await execute_image_studio_operation(
        db,
        user=user,
        provider=body.provider,
        model_id=body.model,
        prompt=body.prompt,
        is_edit=True,
        reference_upload_ids=body.reference_upload_ids,
        negative_prompt=body.negative_prompt,
        style_preset=body.style_preset,
        aspect_ratio=body.aspect_ratio,
        resolution=body.resolution,
        size=body.size,
        quality=body.quality,
        thinking_level=body.thinking_level,
        background=body.background,
        num_images=body.num_images,
        confirm_paid=body.confirm_paid,
        conversation_id=body.conversation_id,
        app_settings=cfg,
    )
    return {"images": [_serialize_generated(r) for r in recs]}


@router.get("/images/gallery")
async def get_gallery(
    kind: str = "all",  # all | generated | uploaded
    limit: int = 24,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    safe_limit = max(1, min(60, limit))
    safe_offset = max(0, offset)
    items: list[dict[str, Any]] = []
    total = 0

    if kind == "generated":
        g_count = await db.execute(
            select(func.count(GeneratedImage.id)).where(GeneratedImage.user_id == user.id)
        )
        total = int(g_count.scalar() or 0)
        g_res = await db.execute(
            select(GeneratedImage)
            .where(GeneratedImage.user_id == user.id)
            .order_by(GeneratedImage.created_at.desc())
            .limit(safe_limit)
            .offset(safe_offset)
        )
        items = [_serialize_generated(g) for g in g_res.scalars().all()]
    elif kind == "uploaded":
        u_count = await db.execute(
            select(func.count(UploadedImage.id)).where(UploadedImage.user_id == user.id)
        )
        total = int(u_count.scalar() or 0)
        u_res = await db.execute(
            select(UploadedImage)
            .where(UploadedImage.user_id == user.id)
            .order_by(UploadedImage.created_at.desc())
            .limit(safe_limit)
            .offset(safe_offset)
        )
        items = [_serialize_uploaded(u) for u in u_res.scalars().all()]
    elif kind == "all":
        g_count = await db.execute(
            select(func.count(GeneratedImage.id)).where(GeneratedImage.user_id == user.id)
        )
        u_count = await db.execute(
            select(func.count(UploadedImage.id)).where(UploadedImage.user_id == user.id)
        )
        total = int(g_count.scalar() or 0) + int(u_count.scalar() or 0)

        combined = union_all(
            select(GeneratedImage.id.label("id"), literal("generated").label("kind"), GeneratedImage.created_at.label("created_at")).where(GeneratedImage.user_id == user.id),
            select(UploadedImage.id.label("id"), literal("uploaded").label("kind"), UploadedImage.created_at.label("created_at")).where(UploadedImage.user_id == user.id),
        ).subquery()

        page_rows = (
            await db.execute(
                select(combined.c.id, combined.c.kind)
                .order_by(combined.c.created_at.desc())
                .limit(safe_limit)
                .offset(safe_offset)
            )
        ).all()

        gen_ids = [r[0] for r in page_rows if r[1] == "generated"]
        up_ids = [r[0] for r in page_rows if r[1] == "uploaded"]
        gen_map = (
            {
                g.id: _serialize_generated(g)
                for g in (await db.execute(select(GeneratedImage).where(GeneratedImage.id.in_(gen_ids)))).scalars().all()
            }
            if gen_ids
            else {}
        )
        up_map = (
            {
                u.id: _serialize_uploaded(u)
                for u in (await db.execute(select(UploadedImage).where(UploadedImage.id.in_(up_ids)))).scalars().all()
            }
            if up_ids
            else {}
        )
        for row_id, row_kind in page_rows:
            serialized = gen_map.get(row_id) if row_kind == "generated" else up_map.get(row_id)
            if serialized is not None:
                items.append(serialized)
    else:
        raise HTTPException(status_code=400, detail="kind must be 'all', 'generated', or 'uploaded'.")

    return {"items": items, "total": total, "limit": safe_limit, "offset": safe_offset}


def _checked_storage_path(raw_path: str, cfg: Settings) -> Path:
    try:
        return ensure_path_within_storage(Path(raw_path), cfg.active_storage_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access denied: file path outside storage directory.") from exc


@router.get("/images/file/{kind}/{image_id}")
async def serve_image_file(
    kind: str,
    image_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    if kind in ("generated", "thumb_generated"):
        res = await db.execute(
            select(GeneratedImage).where(GeneratedImage.id == image_id, GeneratedImage.user_id == user.id)
        )
        rec = res.scalar_one_or_none()
        if rec is None:
            raise HTTPException(status_code=404, detail="Generated image not found.")
        path = _checked_storage_path(rec.thumb_path if kind == "thumb_generated" else rec.file_path, cfg)
        media = "image/webp" if kind == "thumb_generated" else rec.mime_type
    elif kind in ("uploaded", "thumb_uploaded"):
        res = await db.execute(
            select(UploadedImage).where(UploadedImage.id == image_id, UploadedImage.user_id == user.id)
        )
        rec = res.scalar_one_or_none()
        if rec is None:
            raise HTTPException(status_code=404, detail="Uploaded image not found.")
        path = _checked_storage_path(rec.thumb_path if kind == "thumb_uploaded" else rec.file_path, cfg)
        media = "image/webp" if kind == "thumb_uploaded" else rec.mime_type
    else:
        raise HTTPException(status_code=400, detail="Invalid image file kind.")

    if not path.exists():
        raise HTTPException(status_code=404, detail="Image file missing on disk.")

    return FileResponse(
        path=path,
        media_type=media,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.get("/images/download/{image_id}")
async def download_generated_image(
    image_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    res = await db.execute(
        select(GeneratedImage).where(GeneratedImage.id == image_id, GeneratedImage.user_id == user.id)
    )
    rec = res.scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Image not found.")
    path = _checked_storage_path(rec.file_path, cfg)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Image file missing on disk.")
    ext = path.suffix or ".png"
    return FileResponse(
        path=path,
        media_type=rec.mime_type,
        filename=f"nexus-ai-{rec.id[:8]}{ext}",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete("/images/{kind}/{image_id}")
async def delete_image_item(
    kind: str,
    image_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    if kind == "generated":
        res = await db.execute(
            select(GeneratedImage).where(GeneratedImage.id == image_id, GeneratedImage.user_id == user.id)
        )
        rec = res.scalar_one_or_none()
        if rec is None:
            raise HTTPException(status_code=404, detail="Generated image not found.")
        for raw_p in (rec.file_path, rec.thumb_path):
            if raw_p:
                p = _checked_storage_path(raw_p, cfg)
                if p.exists():
                    p.unlink(missing_ok=True)
        await db.delete(rec)
        await db.commit()
        return {"deleted": True, "kind": kind, "id": image_id}

    if kind == "uploaded":
        res = await db.execute(
            select(UploadedImage).where(UploadedImage.id == image_id, UploadedImage.user_id == user.id)
        )
        rec = res.scalar_one_or_none()
        if rec is None:
            raise HTTPException(status_code=404, detail="Uploaded image not found.")
        for raw_p in (rec.file_path, rec.thumb_path):
            if raw_p:
                p = _checked_storage_path(raw_p, cfg)
                if p.exists():
                    p.unlink(missing_ok=True)
        await db.delete(rec)
        await db.commit()
        return {"deleted": True, "kind": kind, "id": image_id}

    raise HTTPException(status_code=400, detail="kind must be 'generated' or 'uploaded'.")


@router.post("/capability-test/run")
async def run_capability_test(
    body: CapabilityTestRunRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Live provider capability verification lab (auth, text chat, real image gen, real image edit)."""
    await image_limiter.check(client_rate_key(request, "capability_test"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    if not provider_registry.has(body.provider):
        raise HTTPException(status_code=400, detail=f"Unknown provider '{body.provider}'.")

    t0 = time.monotonic()
    if body.test_type == "auth":
        q = await db.execute(
            select(ProviderApiKey)
            .where(ProviderApiKey.user_id == user.id, ProviderApiKey.provider == body.provider)
            .order_by(ProviderApiKey.is_enabled.desc(), ProviderApiKey.priority.asc())
        )
        rows = list(q.scalars().all())
        if not rows:
            return {
                "passed": False,
                "test_type": "auth",
                "status": "awaiting_configuration",
                "detail": f"No API key configured for '{body.provider}'. Add a key first.",
                "latency_ms": int((time.monotonic() - t0) * 1000),
            }
        enabled_rows = [r for r in rows if r.is_enabled]
        if not enabled_rows:
            return {
                "passed": False,
                "test_type": "auth",
                "status": "disabled",
                "detail": f"All keys configured for '{body.provider}' are currently disabled. Enable a key in Settings.",
                "latency_ms": int((time.monotonic() - t0) * 1000),
            }
        res = await validate_key_row(db, enabled_rows[0], cfg)
        return {
            "passed": res.status == "valid",
            "test_type": "auth",
            "status": res.status,
            "detail": redact_secrets(res.detail),
            "accessible_models_count": len(res.accessible_models),
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }

    model_desc = provider_registry.find_model(body.provider, body.model_id)
    if body.test_type == "text_chat":
        if model_desc and not model_desc.supports_text_chat:
            raise HTTPException(status_code=400, detail=f"Model '{body.model_id}' does not support text chat.")
        if model_desc and model_desc.billing_tier != "free_tier_available" and not body.confirm_paid:
            raise HTTPException(
                status_code=402,
                detail={
                    "error_code": "PAID_CONFIRMATION_REQUIRED",
                    "message": f"Chat test on '{body.model_id}' uses a paid model. Confirm to execute live API test.",
                },
            )
        adapter = provider_registry.get(body.provider)

        async def _chat_run(api_key: str, key_row):
            r = await adapter.chat_complete(
                api_key,
                body.model_id,
                [{"role": "user", "content": body.prompt or "Reply with exactly: NEXUS OK", "images": []}],
                temperature=0.2,
                base_url=key_row.base_url,
            )
            return r, {
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "usage_source": r.usage_source,
            }

        try:
            chat_res, used_key, meta = await execute_with_failover(
                db,
                user_id=user.id,
                provider=body.provider,
                model_id=body.model_id,
                operation="capability_test_chat",
                runner=_chat_run,
                app_settings=cfg,
            )
            return {
                "passed": True,
                "test_type": "text_chat",
                "provider": body.provider,
                "model": body.model_id,
                "key_label": used_key.label,
                "response_preview": chat_res.text[:300],
                "usage": meta,
                "latency_ms": int((time.monotonic() - t0) * 1000),
            }
        except ProviderCallError as exc:
            return {
                "passed": False,
                "test_type": "text_chat",
                "error_code": exc.error_code,
                "detail": redact_secrets(exc.message),
                "latency_ms": int((time.monotonic() - t0) * 1000),
            }

    # image_generate or image_edit
    is_edit = body.test_type == "image_edit"
    recs = await execute_image_studio_operation(
        db,
        user=user,
        provider=body.provider,
        model_id=body.model_id,
        prompt=body.prompt,
        is_edit=is_edit,
        reference_upload_ids=[body.source_upload_id] if body.source_upload_id else [],
        confirm_paid=body.confirm_paid,
        app_settings=cfg,
    )
    return {
        "passed": len(recs) > 0,
        "test_type": body.test_type,
        "provider": body.provider,
        "model": body.model_id,
        "generated_image": _serialize_generated(recs[0]),
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }
