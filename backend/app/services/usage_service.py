"""Aggregates local API usage counts, provider-reported usage, key pool health, and storage stats."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.models import ApiUsageEvent, GeneratedImage, Provider, ProviderApiKey, UploadedImage
from app.providers.registry import provider_registry


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


async def build_usage_dashboard(db: AsyncSession, user_id: str) -> dict[str, Any]:
    """Compute real key-pool metrics, distinguishing locally counted usage from provider-reported data."""
    keys_res = await db.execute(
        select(ProviderApiKey)
        .where(ProviderApiKey.user_id == user_id)
        .order_by(ProviderApiKey.provider.asc(), ProviderApiKey.priority.asc())
    )
    keys = list(keys_res.scalars().all())
    now = _utcnow()

    total_keys = len(keys)
    disabled_keys = 0
    valid_keys = 0
    invalid_keys = 0
    cooling_down_keys = 0
    quota_exhausted_keys = 0
    awaiting_validation_keys = 0
    permission_denied_keys = 0

    key_rows_out: list[dict[str, Any]] = []
    for k in keys:
        cd = k.cooldown_until
        if cd is not None and cd.tzinfo is None:
            cd = cd.replace(tzinfo=timezone.utc)
        is_cooling = k.status == "rate_limited" and cd is not None and cd > now
        if not k.is_enabled:
            disabled_keys += 1
        elif k.status == "valid" or (k.status == "rate_limited" and not is_cooling):
            valid_keys += 1
        elif k.status == "invalid":
            invalid_keys += 1
        elif is_cooling:
            cooling_down_keys += 1
        elif k.status == "quota_exhausted":
            quota_exhausted_keys += 1
        elif k.status == "permission_denied":
            permission_denied_keys += 1
        elif k.status == "awaiting_validation":
            awaiting_validation_keys += 1

        official_quota = {}
        if k.official_quota_info_json:
            try:
                official_quota = json.loads(k.official_quota_info_json)
            except Exception:
                official_quota = {}

        key_rows_out.append(
            {
                "id": k.id,
                "provider": k.provider,
                "label": k.label,
                "masked_key": k.masked_key,
                "priority": k.priority,
                "is_enabled": k.is_enabled,
                "status": k.status,
                "status_detail": k.status_detail,
                "cooldown_seconds_remaining": max(0, int((cd - now).total_seconds())) if is_cooling and cd else 0,
                "last_validated_at": k.last_validated_at.isoformat() if k.last_validated_at else None,
                "local_counts": {
                    "requests": k.local_request_count,
                    "successes": k.local_success_count,
                    "errors": k.local_error_count,
                    "images_generated": k.local_image_count,
                    "estimated_cost_usd": round(k.local_estimated_cost_usd, 4),
                },
                "provider_reported": {
                    "input_tokens": k.local_input_tokens,
                    "output_tokens": k.local_output_tokens,
                    "official_quota_info": official_quota,
                },
            }
        )

    prov_res = await db.execute(select(Provider).order_by(Provider.id.asc()))
    providers_out = []
    for p in prov_res.scalars().all():
        desc = provider_registry.get(p.id).descriptor() if provider_registry.has(p.id) else None
        providers_out.append(
            {
                "id": p.id,
                "display_name": p.display_name,
                "billing_tier": p.billing_tier,
                "status": p.status,
                "last_tested_at": p.last_tested_at.isoformat() if p.last_tested_at else None,
                "last_error": p.last_error,
                "free_tier_summary": desc.free_tier_summary if desc else "",
                "paid_only_summary": desc.paid_only_summary if desc else "",
            }
        )

    # Split usage aggregates strictly by usage_source
    ev_res = await db.execute(
        select(
            ApiUsageEvent.usage_source,
            func.count(ApiUsageEvent.id),
            func.coalesce(func.sum(ApiUsageEvent.input_tokens), 0),
            func.coalesce(func.sum(ApiUsageEvent.output_tokens), 0),
            func.coalesce(func.sum(ApiUsageEvent.image_count), 0),
            func.coalesce(func.sum(ApiUsageEvent.estimated_cost_usd), 0.0),
        )
        .where(ApiUsageEvent.user_id == user_id)
        .group_by(ApiUsageEvent.usage_source)
    )
    by_source: dict[str, dict[str, Any]] = {}
    for src, cnt, in_t, out_t, imgs, cost in ev_res.all():
        by_source[str(src)] = {
            "requests": int(cnt),
            "input_tokens": int(in_t),
            "output_tokens": int(out_t),
            "images": int(imgs),
            "estimated_cost_usd": round(float(cost), 4),
        }

    recent_res = await db.execute(
        select(ApiUsageEvent)
        .where(ApiUsageEvent.user_id == user_id)
        .order_by(ApiUsageEvent.created_at.desc())
        .limit(20)
    )
    recent_events = [
        {
            "id": e.id,
            "provider": e.provider,
            "model": e.model,
            "key_label": e.key_label,
            "operation": e.operation,
            "status": e.status,
            "usage_source": e.usage_source,
            "input_tokens": e.input_tokens,
            "output_tokens": e.output_tokens,
            "image_count": e.image_count,
            "estimated_cost_usd": round(e.estimated_cost_usd, 4),
            "latency_ms": e.latency_ms,
            "retries": e.retries,
            "cancelled": e.cancelled,
            "error_code": e.error_code,
            "created_at": e.created_at.isoformat(),
        }
        for e in recent_res.scalars().all()
    ]

    return {
        "key_pool_summary": {
            "total_keys": total_keys,
            "disabled_keys": disabled_keys,
            "valid_keys": valid_keys,
            "invalid_keys": invalid_keys,
            "cooling_down_keys": cooling_down_keys,
            "quota_exhausted_keys": quota_exhausted_keys,
            "awaiting_validation_keys": awaiting_validation_keys,
            "permission_denied_keys": permission_denied_keys,
        },
        "providers": providers_out,
        "keys": key_rows_out,
        "usage_breakdown": {
            "provider_reported": by_source.get("provider_reported", {"requests": 0, "input_tokens": 0, "output_tokens": 0, "images": 0, "estimated_cost_usd": 0.0}),
            "local_estimate": by_source.get("local_estimate", {"requests": 0, "input_tokens": 0, "output_tokens": 0, "images": 0, "estimated_cost_usd": 0.0}),
            "note": (
                "NEXUS AI separates tokens/quotas officially returned by provider APIs from "
                "locally tracked request counts and documented rate estimates. Exact account billing balances "
                "must be verified on each provider's billing console."
            ),
        },
        "recent_events": recent_events,
    }


async def build_storage_stats(
    db: AsyncSession, user_id: str, app_settings: Settings | None = None
) -> dict[str, Any]:
    cfg = app_settings or default_settings
    up_count_res = await db.execute(
        select(func.count(UploadedImage.id)).where(UploadedImage.user_id == user_id)
    )
    gen_count_res = await db.execute(
        select(func.count(GeneratedImage.id)).where(GeneratedImage.user_id == user_id)
    )
    uploads_bytes = _dir_size_bytes(cfg.active_uploads_dir)
    generated_bytes = _dir_size_bytes(cfg.active_generated_dir)
    thumbs_bytes = _dir_size_bytes(cfg.active_thumbs_dir)
    db_file = cfg.active_storage_dir / "nexus.db"
    db_bytes = db_file.stat().st_size if db_file.exists() else 0

    return {
        "uploaded_count": int(up_count_res.scalar() or 0),
        "generated_count": int(gen_count_res.scalar() or 0),
        "uploads_bytes": uploads_bytes,
        "generated_bytes": generated_bytes,
        "thumbs_bytes": thumbs_bytes,
        "database_bytes": db_bytes,
        "total_bytes": uploads_bytes + generated_bytes + thumbs_bytes + db_bytes,
    }
