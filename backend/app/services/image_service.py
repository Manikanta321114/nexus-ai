"""Image Studio generation, reference editing, cost estimation, and capability test service."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.models import GeneratedImage, UploadedImage, User, UserSettings
from app.providers.base import GeneratedImageArtifact, ModelDescriptor, ProviderCallError
from app.providers.catalog import estimate_image_generation_cost
from app.providers.registry import provider_registry
from app.security.sanitizer import ensure_path_within_storage, redact_secrets
from app.security.uploads import create_generated_thumbnail
from app.services.key_manager import execute_with_failover


STYLE_PRESETS: dict[str, str] = {
    "none": "",
    "cinematic_photography": "cinematic photography, dramatic volumetric lighting, 35mm anamorphic lens, rich color grading, photorealistic detail",
    "superhero_portrait": "cinematic superhero character portrait, dramatic rim lighting, atmospheric mist, highly detailed costume textures, movie still",
    "realistic_environment": "hyper-realistic architectural and environmental photography, natural global illumination, crisp depth of field, authentic materials",
    "movie_poster": "dramatic theatrical movie poster composition, balanced focal hierarchy, moody contrast, blockbuster film aesthetic",
    "studio_portrait": "editorial studio portrait photography, softbox key light, crisp catchlights, shallow depth of field, natural skin texture",
    "oil_painting": "classic fine-art oil painting on textured canvas, expressive brushwork, luminous chiaroscuro lighting",
    "cyberpunk_neon": "futuristic cyberpunk night atmosphere, rain-slicked reflections, electric blue and violet neon accents, cinematic framing",
}


def compose_styled_prompt(prompt: str, style_preset: str | None) -> str:
    clean_prompt = prompt.strip()
    if not style_preset or style_preset == "none":
        return clean_prompt
    cue = STYLE_PRESETS.get(style_preset, "").strip()
    if not cue:
        return clean_prompt
    return f"{clean_prompt}\n\nStyle direction: {cue}"


def validate_image_request_against_schema(
    model_desc: ModelDescriptor,
    *,
    is_edit: bool,
    reference_count: int,
    negative_prompt: str | None,
    aspect_ratio: str | None,
    resolution: str | None,
    size: str | None,
    quality: str | None,
    thinking_level: str | None,
    background: str | None,
    num_images: int,
) -> None:
    """Strictly validate request parameters against the selected model's verified ImageParameterSchema."""
    if is_edit:
        if not model_desc.supports_image_edit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "UNSUPPORTED_OPERATION",
                    "message": f"Model '{model_desc.display_name}' does not support image editing. Choose an image-editing capable model.",
                },
            )
        if reference_count < 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "MISSING_REFERENCE_IMAGE",
                    "message": "Image editing requires at least one uploaded reference image.",
                },
            )
    else:
        if not model_desc.supports_image_generation and not model_desc.supports_image_edit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "UNSUPPORTED_OPERATION",
                    "message": f"Model '{model_desc.display_name}' is not an image generation model.",
                },
            )
        if reference_count == 0 and not model_desc.supports_image_generation:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "REQUIRES_INPUT_IMAGE",
                    "message": f"Model '{model_desc.display_name}' is an image-to-image editing model and requires an input photo.",
                },
            )

    schema = model_desc.parameter_schema
    if not schema:
        return

    if reference_count > 0:
        if not schema.supports_reference_images:
            raise HTTPException(
                status_code=400,
                detail={
                    "error_code": "REFERENCE_IMAGES_UNSUPPORTED",
                    "message": f"Model '{model_desc.display_name}' does not accept reference image inputs.",
                },
            )
        if reference_count > schema.max_reference_images:
            raise HTTPException(
                status_code=400,
                detail={
                    "error_code": "TOO_MANY_REFERENCE_IMAGES",
                    "message": f"Model '{model_desc.display_name}' supports at most {schema.max_reference_images} reference image(s).",
                },
            )

    if negative_prompt and negative_prompt.strip() and not schema.supports_negative_prompt:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "UNSUPPORTED_PARAMETER",
                "message": f"Model '{model_desc.display_name}' does not support a separate negative_prompt parameter.",
            },
        )

    if num_images > schema.max_num_images or num_images < 1:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "UNSUPPORTED_PARAMETER",
                "message": f"Model '{model_desc.display_name}' supports between 1 and {schema.max_num_images} image(s) per request.",
            },
        )

    if aspect_ratio and schema.aspect_ratios and aspect_ratio not in schema.aspect_ratios:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "UNSUPPORTED_PARAMETER",
                "message": f"Aspect ratio '{aspect_ratio}' is not supported by '{model_desc.display_name}'. Supported: {', '.join(schema.aspect_ratios)}.",
            },
        )

    if resolution and schema.resolutions and resolution not in schema.resolutions:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "UNSUPPORTED_PARAMETER",
                "message": f"Resolution '{resolution}' is not supported by '{model_desc.display_name}'. Supported: {', '.join(schema.resolutions)}.",
            },
        )

    if quality and schema.qualities and quality not in schema.qualities:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "UNSUPPORTED_PARAMETER",
                "message": f"Quality '{quality}' is not supported by '{model_desc.display_name}'. Supported: {', '.join(schema.qualities)}.",
            },
        )

    if thinking_level and schema.thinking_levels and thinking_level not in schema.thinking_levels:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "UNSUPPORTED_PARAMETER",
                "message": f"Thinking level '{thinking_level}' is not supported by '{model_desc.display_name}'.",
            },
        )

    if background and background != "auto":
        if not schema.backgrounds or background not in schema.backgrounds:
            raise HTTPException(
                status_code=400,
                detail={
                    "error_code": "UNSUPPORTED_PARAMETER",
                    "message": f"Background mode '{background}' is not supported by '{model_desc.display_name}'.",
                },
            )


def build_cost_estimate_payload(
    model_desc: ModelDescriptor,
    *,
    resolution: str | None = None,
    quality: str | None = None,
    num_images: int = 1,
) -> dict[str, Any]:
    est_usd, pricing_note = estimate_image_generation_cost(
        model_desc, resolution=resolution, quality=quality, num_images=num_images
    )
    is_paid = model_desc.billing_tier != "free_tier_available"
    return {
        "provider": model_desc.provider,
        "model": model_desc.id,
        "display_name": model_desc.display_name,
        "billing_tier": model_desc.billing_tier,
        "is_paid": is_paid,
        "estimated_cost_usd": est_usd,
        "pricing_note": pricing_note,
        "warning_message": (
            f"Paid API Operation: {model_desc.display_name} ({model_desc.billing_tier.replace('_', ' ')}) "
            + (f"is estimated at ~${est_usd:.4f} USD for {num_images} image(s). " if est_usd is not None else "")
            + (model_desc.paid_only_note or "")
        ).strip()
        if is_paid
        else "Free tier model.",
    }


async def _load_reference_uploads(
    db: AsyncSession, user_id: str, upload_ids: list[str], app_settings: Settings
) -> list[tuple[UploadedImage, bytes]]:
    loaded: list[tuple[UploadedImage, bytes]] = []
    for uid in upload_ids:
        res = await db.execute(
            select(UploadedImage).where(UploadedImage.id == uid, UploadedImage.user_id == user_id)
        )
        up = res.scalar_one_or_none()
        if up is None:
            raise HTTPException(status_code=404, detail=f"Uploaded image '{uid}' not found.")
        try:
            p = ensure_path_within_storage(Path(up.file_path), app_settings.active_storage_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Access denied: upload path outside storage boundary.") from exc
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"Uploaded image file for '{uid}' is missing.")
        loaded.append((up, p.read_bytes()))
    return loaded


def _persist_generated_artifact(
    artifact: GeneratedImageArtifact,
    *,
    user_id: str,
    conversation_id: str | None,
    source_upload_id: str | None,
    mode: str,
    prompt: str,
    negative_prompt: str | None,
    style_preset: str | None,
    provider: str,
    model_id: str,
    api_key_id: str,
    aspect_ratio: str | None,
    resolution: str | None,
    size: str | None,
    quality: str | None,
    num_images: int,
    batch_group_id: str,
    est_cost: float,
    app_settings: Settings,
) -> GeneratedImage:
    gen_id = str(uuid.uuid4())
    ext = ".png"
    if "jpeg" in artifact.mime_type or "jpg" in artifact.mime_type:
        ext = ".jpg"
    elif "webp" in artifact.mime_type:
        ext = ".webp"

    app_settings.active_generated_dir.mkdir(parents=True, exist_ok=True)
    file_path = app_settings.active_generated_dir / f"{gen_id}{ext}"
    file_path.write_bytes(artifact.image_bytes)
    thumb_path, width, height = create_generated_thumbnail(
        artifact.image_bytes, app_settings.active_thumbs_dir, gen_id
    )

    meta = dict(artifact.metadata)
    if artifact.revised_prompt:
        meta["revised_prompt"] = artifact.revised_prompt

    return GeneratedImage(
        id=gen_id,
        user_id=user_id,
        conversation_id=conversation_id,
        source_upload_id=source_upload_id,
        mode=mode,
        prompt=prompt,
        negative_prompt=negative_prompt,
        style_preset=style_preset,
        provider=provider,
        model=model_id,
        api_key_id=api_key_id,
        aspect_ratio=aspect_ratio,
        resolution=resolution,
        size=size,
        quality=quality,
        num_images=num_images,
        batch_group_id=batch_group_id,
        file_path=str(file_path),
        thumb_path=str(thumb_path),
        mime_type=artifact.mime_type,
        width=width,
        height=height,
        estimated_cost_usd=est_cost,
        status="completed",
        metadata_json=json.dumps(meta) if meta else None,
    )


async def execute_image_studio_operation(
    db: AsyncSession,
    *,
    user: User,
    provider: str,
    model_id: str,
    prompt: str,
    is_edit: bool,
    reference_upload_ids: list[str] | None = None,
    negative_prompt: str | None = None,
    style_preset: str | None = None,
    aspect_ratio: str | None = None,
    resolution: str | None = None,
    size: str | None = None,
    quality: str | None = None,
    thinking_level: str | None = None,
    background: str | None = None,
    num_images: int = 1,
    confirm_paid: bool = False,
    conversation_id: str | None = None,
    app_settings: Settings | None = None,
) -> list[GeneratedImage]:
    cfg = app_settings or default_settings
    if not provider_registry.has(provider):
        raise HTTPException(status_code=400, detail=f"Unknown provider '{provider}'.")
    model_desc = provider_registry.find_model(provider, model_id)
    if model_desc is None:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "MODEL_NOT_FOUND", "message": f"Model '{model_id}' is not in verified catalog for '{provider}'."},
        )

    ref_ids = [r for r in (reference_upload_ids or []) if r]
    validate_image_request_against_schema(
        model_desc,
        is_edit=is_edit,
        reference_count=len(ref_ids),
        negative_prompt=negative_prompt,
        aspect_ratio=aspect_ratio,
        resolution=resolution,
        size=size,
        quality=quality,
        thinking_level=thinking_level,
        background=background,
        num_images=num_images,
    )

    # Check paid confirmation policy
    s_res = await db.execute(select(UserSettings).where(UserSettings.user_id == user.id))
    user_settings = s_res.scalar_one_or_none()
    require_confirm = user_settings.warn_before_paid_generation if user_settings else True
    cost_payload = build_cost_estimate_payload(
        model_desc, resolution=resolution, quality=quality, num_images=num_images
    )
    if cost_payload["is_paid"] and require_confirm and not confirm_paid:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "error_code": "PAID_CONFIRMATION_REQUIRED",
                "message": cost_payload["warning_message"],
                "estimate": cost_payload,
            },
        )

    loaded_refs = await _load_reference_uploads(db, user.id, ref_ids, cfg) if ref_ids else []
    ref_pairs = [(b, u.mime_type) for u, b in loaded_refs]
    final_prompt = compose_styled_prompt(prompt, style_preset)
    adapter = provider_registry.get(provider)
    est_total = float(cost_payload["estimated_cost_usd"] or 0.0)

    async def _runner(api_key: str, key_row):
        if is_edit or ref_pairs:
            artifacts = await adapter.edit_image(
                api_key,
                model_id,
                final_prompt,
                ref_pairs,
                negative_prompt=negative_prompt,
                aspect_ratio=aspect_ratio,
                resolution=resolution,
                size=size,
                quality=quality,
                thinking_level=thinking_level,
                background=background,
                num_images=num_images,
                base_url=key_row.base_url,
            )
        else:
            artifacts = await adapter.generate_image(
                api_key,
                model_id,
                final_prompt,
                negative_prompt=negative_prompt,
                aspect_ratio=aspect_ratio,
                resolution=resolution,
                size=size,
                quality=quality,
                thinking_level=thinking_level,
                background=background,
                num_images=num_images,
                base_url=key_row.base_url,
            )
        in_tok = sum(a.input_tokens for a in artifacts)
        out_tok = sum(a.output_tokens for a in artifacts)
        usage_src = artifacts[0].usage_source if artifacts else "local_estimate"
        return artifacts, {
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "image_count": len(artifacts),
            "estimated_cost_usd": est_total,
            "usage_source": usage_src,
        }

    try:
        artifacts, used_key, _meta = await execute_with_failover(
            db,
            user_id=user.id,
            provider=provider,
            model_id=model_id,
            operation="image_edit" if (is_edit or ref_pairs) else "image_generate",
            runner=_runner,
            is_image_dispatch=True,
            app_settings=cfg,
        )
    except ProviderCallError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "error_code": exc.error_code,
                "message": redact_secrets(exc.message),
                "retry_after_seconds": exc.retry_after_seconds,
                "action": "ADD_NEW_API_KEY" if exc.error_code in ("ALL_KEYS_EXHAUSTED", "NO_KEY_CONFIGURED") else None,
            },
        ) from exc

    batch_group_id = str(uuid.uuid4())
    per_img_cost = round(est_total / max(1, len(artifacts)), 4)
    records: list[GeneratedImage] = []
    for art in artifacts:
        rec = _persist_generated_artifact(
            art,
            user_id=user.id,
            conversation_id=conversation_id,
            source_upload_id=ref_ids[0] if ref_ids else None,
            mode="edit" if (is_edit or ref_pairs) else "generate",
            prompt=prompt,
            negative_prompt=negative_prompt,
            style_preset=style_preset,
            provider=provider,
            model_id=model_id,
            api_key_id=used_key.id,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            size=size,
            quality=quality,
            num_images=num_images,
            batch_group_id=batch_group_id,
            est_cost=per_img_cost,
            app_settings=cfg,
        )
        db.add(rec)
        records.append(rec)

    await db.commit()
    for rec in records:
        await db.refresh(rec)
    return records


async def run_chat_image_action(
    db: AsyncSession,
    *,
    user: User,
    conversation_id: str,
    prompt: str,
    provider: str,
    model_id: str,
    attached_image_id: str | None,
    intent: str,
    app_settings: Settings,
) -> GeneratedImage:
    """Helper invoked by Chat SSE after explicit user confirmation for image intents."""
    recs = await execute_image_studio_operation(
        db,
        user=user,
        provider=provider,
        model_id=model_id,
        prompt=prompt,
        is_edit=(intent == "image_editing" and attached_image_id is not None),
        reference_upload_ids=[attached_image_id] if attached_image_id else [],
        confirm_paid=True,
        conversation_id=conversation_id,
        app_settings=app_settings,
    )
    return recs[0]
