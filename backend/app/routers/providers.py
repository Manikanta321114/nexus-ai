"""Provider management, multi-key API key manager, model discovery, and capability test endpoints."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.database import get_db
from app.models import ApiUsageEvent, Provider, ProviderApiKey, User
from app.providers.base import ProviderCallError
from app.providers.registry import provider_registry
from app.security.auth import get_current_user
from app.security.rate_limit import SlidingWindowRateLimiter, client_rate_key
from app.security.sanitizer import redact_secrets
from app.services.key_manager import (
    add_api_key,
    delete_api_key,
    execute_with_failover,
    get_eligible_keys,
    replace_or_update_key,
    validate_key_row,
)
from app.services.usage_service import build_usage_dashboard


router = APIRouter(prefix="/api", tags=["providers_and_keys"])
test_limiter = SlidingWindowRateLimiter(max_requests=25, window_seconds=60)


class ValidateCandidateKeyRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    api_key: str = Field(..., min_length=8, max_length=512)
    base_url: str | None = Field(default=None, max_length=500)


class AddKeyRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    label: str = Field(..., min_length=1, max_length=120)
    api_key: str = Field(..., min_length=8, max_length=512)
    priority: int = Field(default=1, ge=1, le=999)
    base_url: str | None = Field(default=None, max_length=500)
    validate_now: bool = Field(default=True)


class UpdateKeyRequest(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    priority: int | None = Field(default=None, ge=1, le=999)
    is_enabled: bool | None = None
    api_key: str | None = Field(default=None, min_length=8, max_length=512)
    base_url: str | None = Field(default=None, max_length=500)
    validate_now: bool = Field(default=True)


class ProviderTestRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    api_key: str | None = Field(default=None, max_length=512)
    base_url: str | None = Field(default=None, max_length=500)
    key_id: str | None = Field(default=None, max_length=64)


class CapabilityTestRequest(BaseModel):
    provider: str = Field(..., min_length=2, max_length=64)
    model_id: str = Field(..., min_length=1, max_length=160)
    test_type: str = Field(..., pattern="^(auth|text_chat|image_generate|image_edit)$")
    prompt: str = Field(default="A serene glowing crystal orb on dark obsidian stone, studio photography", max_length=500)
    source_upload_id: str | None = Field(default=None, max_length=64)
    confirm_paid: bool = Field(default=False)


def _serialize_key(k: ProviderApiKey) -> dict[str, Any]:
    accessible_models: list[str] = []
    if k.accessible_models_json:
        try:
            accessible_models = json.loads(k.accessible_models_json)
        except Exception:
            accessible_models = []
    official_quota: dict[str, Any] = {}
    if k.official_quota_info_json:
        try:
            official_quota = json.loads(k.official_quota_info_json)
        except Exception:
            official_quota = {}
    return {
        "id": k.id,
        "provider": k.provider,
        "label": k.label,
        "masked_key": k.masked_key,
        "priority": k.priority,
        "is_enabled": k.is_enabled,
        "status": k.status,
        "status_detail": k.status_detail,
        "account_group": k.account_group,
        "cooldown_until": k.cooldown_until.isoformat() if k.cooldown_until else None,
        "last_validated_at": k.last_validated_at.isoformat() if k.last_validated_at else None,
        "accessible_models_count": len(accessible_models),
        "official_quota_info": official_quota,
        "base_url": k.base_url,
        "source": k.source,
        "local_request_count": k.local_request_count,
        "local_success_count": k.local_success_count,
        "local_error_count": k.local_error_count,
        "local_input_tokens": k.local_input_tokens,
        "local_output_tokens": k.local_output_tokens,
        "local_image_count": k.local_image_count,
        "local_estimated_cost_usd": round(k.local_estimated_cost_usd, 4),
        "created_at": k.created_at.isoformat(),
    }


@router.get("/providers")
async def list_providers(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prov_res = await db.execute(select(Provider).order_by(Provider.id.asc()))
    db_providers = {p.id: p for p in prov_res.scalars().all()}

    keys_res = await db.execute(
        select(ProviderApiKey).where(ProviderApiKey.user_id == user.id)
    )
    all_keys = list(keys_res.scalars().all())

    out: list[dict[str, Any]] = []
    for desc in provider_registry.list_descriptors():
        db_row = db_providers.get(desc.id)
        p_keys = [k for k in all_keys if k.provider == desc.id]
        valid_count = sum(1 for k in p_keys if k.is_enabled and k.status == "valid")
        out.append(
            {
                **desc.to_dict(),
                "status": db_row.status if db_row else "awaiting_configuration",
                "last_tested_at": db_row.last_tested_at.isoformat() if db_row and db_row.last_tested_at else None,
                "last_error": db_row.last_error if db_row else None,
                "total_keys": len(p_keys),
                "valid_keys": valid_count,
            }
        )
    return {"providers": out}


@router.get("/models")
async def list_models(
    provider: str | None = None,
    capability: str | None = None,  # chat | image_gen | image_edit
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    keys_res = await db.execute(
        select(ProviderApiKey).where(
            ProviderApiKey.user_id == user.id,
            ProviderApiKey.is_enabled.is_(True),
            ProviderApiKey.status == "valid",
        )
    )
    valid_keys = list(keys_res.scalars().all())
    live_by_provider: dict[str, set[str]] = {}
    gemini_methods_by_model: dict[str, list[str]] = {}
    for k in valid_keys:
        if k.accessible_models_json:
            try:
                live_by_provider.setdefault(k.provider, set()).update(
                    json.loads(k.accessible_models_json)
                )
            except Exception:
                pass
        if k.provider == "gemini" and k.official_quota_info_json:
            try:
                qinfo = json.loads(k.official_quota_info_json)
                mdetails = qinfo.get("model_details") or {}
                for mid, info in mdetails.items():
                    if isinstance(info, dict) and info.get("methods"):
                        gemini_methods_by_model[mid] = list(info["methods"])
            except Exception:
                pass

    models_out: list[dict[str, Any]] = []
    for m in provider_registry.list_catalog_models(provider):
        if capability == "chat" and not m.supports_text_chat:
            continue
        if capability == "image_gen" and not m.supports_image_generation:
            continue
        if capability == "image_edit" and not m.supports_image_edit:
            continue
        d = m.to_dict()
        p_live = live_by_provider.get(m.provider)
        if p_live is not None:
            if m.provider == "gemini" and m.id in gemini_methods_by_model:
                methods = gemini_methods_by_model[m.id]
                d["supported_methods"] = methods
                d["live_available"] = (m.id in p_live) and ("generateContent" in methods)
            else:
                d["live_available"] = m.id in p_live
        else:
            d["live_available"] = None
        models_out.append(d)

    # Also include dynamically discovered custom compatible chat models from validated custom keys
    if (provider is None or provider == "custom") and capability in (None, "chat"):
        seen_custom: set[str] = set()
        for k in valid_keys:
            if k.provider == "custom" and k.accessible_models_json:
                try:
                    for mid in json.loads(k.accessible_models_json):
                        if mid in seen_custom:
                            continue
                        seen_custom.add(mid)
                        models_out.append(
                            {
                                "id": mid,
                                "provider": "custom",
                                "display_name": f"{mid} (Custom Endpoint)",
                                "description": f"Discovered live from {k.base_url or 'custom endpoint'}.",
                                "billing_tier": "custom",
                                "free_quota_note": "Depends on configured custom provider.",
                                "paid_only_note": "Check custom provider pricing.",
                                "gated_status": "open",
                                "supports_text_chat": True,
                                "supports_streaming": True,
                                "supports_vision_input": False,
                                "supports_image_generation": False,
                                "supports_image_edit": False,
                                "supports_reference_images": False,
                                "max_reference_images": 0,
                                "parameter_schema": None,
                                "context_window": None,
                                "live_available": True,
                                "supported_methods": ["chat.completions"],
                                "metadata_source": f"{k.base_url or 'custom endpoint'}/models",
                                "last_verified": k.last_validated_at.date().isoformat() if k.last_validated_at else "",
                            }
                        )
                except Exception:
                    pass

    return {"models": models_out}


@router.get("/keys")
async def list_keys(
    provider: str | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(ProviderApiKey).where(ProviderApiKey.user_id == user.id)
    if provider:
        stmt = stmt.where(ProviderApiKey.provider == provider)
    stmt = stmt.order_by(ProviderApiKey.provider.asc(), ProviderApiKey.priority.asc(), ProviderApiKey.created_at.asc())
    res = await db.execute(stmt)
    return {"keys": [_serialize_key(k) for k in res.scalars().all()]}


@router.post("/keys/validate")
async def validate_candidate_key(
    body: ValidateCandidateKeyRequest,
    request: Request,
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await test_limiter.check(client_rate_key(request, "validate_key"))
    if not provider_registry.has(body.provider):
        raise HTTPException(status_code=400, detail=f"Unknown provider '{body.provider}'.")
    adapter = provider_registry.get(body.provider)
    res = await adapter.validate_key(body.api_key, base_url=body.base_url)
    return {
        "status": res.status,
        "detail": redact_secrets(res.detail),
        "accessible_models_count": len(res.accessible_models),
        "accessible_models_sample": res.accessible_models[:15],
        "official_quota_info": res.official_quota_info,
        "account_group": res.account_group,
    }


@router.post("/keys", status_code=status.HTTP_201_CREATED)
async def create_key(
    body: AddKeyRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await test_limiter.check(client_rate_key(request, "create_key"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    try:
        key_row, validation = await add_api_key(
            db,
            user_id=user.id,
            provider=body.provider,
            label=body.label,
            raw_key=body.api_key,
            priority=body.priority,
            base_url=body.base_url,
            validate_now=body.validate_now,
            app_settings=cfg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "key": _serialize_key(key_row),
        "validation": {
            "status": validation.status,
            "detail": redact_secrets(validation.detail),
            "accessible_models_count": len(validation.accessible_models),
        }
        if validation
        else None,
    }


@router.patch("/keys/{key_id}")
async def update_key(
    key_id: str,
    body: UpdateKeyRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    res = await db.execute(
        select(ProviderApiKey).where(ProviderApiKey.id == key_id, ProviderApiKey.user_id == user.id)
    )
    key_row = res.scalar_one_or_none()
    if key_row is None:
        raise HTTPException(status_code=404, detail="API key entry not found.")
    try:
        updated, validation = await replace_or_update_key(
            db,
            key_row,
            label=body.label,
            priority=body.priority,
            is_enabled=body.is_enabled,
            raw_key=body.api_key,
            base_url=body.base_url,
            validate_now=body.validate_now,
            app_settings=cfg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "key": _serialize_key(updated),
        "validation": {
            "status": validation.status,
            "detail": redact_secrets(validation.detail),
        }
        if validation
        else None,
    }


@router.post("/keys/{key_id}/validate")
async def revalidate_saved_key(
    key_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await test_limiter.check(client_rate_key(request, "validate_key"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    res = await db.execute(
        select(ProviderApiKey).where(ProviderApiKey.id == key_id, ProviderApiKey.user_id == user.id)
    )
    key_row = res.scalar_one_or_none()
    if key_row is None:
        raise HTTPException(status_code=404, detail="API key entry not found.")
    validation = await validate_key_row(db, key_row, cfg)
    await db.refresh(key_row)
    return {
        "key": _serialize_key(key_row),
        "validation": {
            "status": validation.status,
            "detail": redact_secrets(validation.detail),
            "accessible_models_count": len(validation.accessible_models),
            "official_quota_info": validation.official_quota_info,
        },
    }


@router.delete("/keys/{key_id}")
async def remove_key(
    key_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    res = await db.execute(
        select(ProviderApiKey).where(ProviderApiKey.id == key_id, ProviderApiKey.user_id == user.id)
    )
    key_row = res.scalar_one_or_none()
    if key_row is None:
        raise HTTPException(status_code=404, detail="API key entry not found.")
    provider_id = key_row.provider
    await delete_api_key(db, key_row, cfg)
    revocation_url = provider_registry.get(provider_id).descriptor().revocation_url
    return {
        "deleted": True,
        "provider": provider_id,
        "revocation_guidance": (
            f"Key removed from NEXUS AI vault. If this key was ever exposed, revoke it permanently in the provider console: {revocation_url}"
        ),
    }


@router.post("/providers/test")
async def test_provider_connection(
    body: ProviderTestRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await test_limiter.check(client_rate_key(request, "provider_test"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    if not provider_registry.has(body.provider):
        raise HTTPException(status_code=400, detail=f"Unknown provider '{body.provider}'.")

    if body.api_key and body.api_key.strip():
        res = await provider_registry.get(body.provider).validate_key(
            body.api_key.strip(), base_url=body.base_url
        )
        return {
            "provider": body.provider,
            "status": res.status,
            "detail": redact_secrets(res.detail),
            "accessible_models_count": len(res.accessible_models),
        }

    if body.key_id:
        q = await db.execute(
            select(ProviderApiKey).where(
                ProviderApiKey.id == body.key_id,
                ProviderApiKey.user_id == user.id,
            )
        )
        row = q.scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Key not found.")
        res = await validate_key_row(db, row, cfg)
        return {
            "provider": body.provider,
            "key_id": row.id,
            "status": res.status,
            "detail": redact_secrets(res.detail),
            "accessible_models_count": len(res.accessible_models),
        }

    # Test highest-priority enabled key for provider
    q = await db.execute(
        select(ProviderApiKey)
        .where(
            ProviderApiKey.user_id == user.id,
            ProviderApiKey.provider == body.provider,
            ProviderApiKey.is_enabled.is_(True),
        )
        .order_by(ProviderApiKey.priority.asc())
    )
    rows = list(q.scalars().all())
    if not rows:
        return {
            "provider": body.provider,
            "status": "awaiting_configuration",
            "detail": "No API keys configured for this provider.",
            "accessible_models_count": 0,
        }
    res = await validate_key_row(db, rows[0], cfg)
    return {
        "provider": body.provider,
        "key_id": rows[0].id,
        "status": res.status,
        "detail": redact_secrets(res.detail),
        "accessible_models_count": len(res.accessible_models),
    }


@router.get("/usage")
async def get_usage_dashboard(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await build_usage_dashboard(db, user.id)
