"""Multi-key management, live validation, and provider-aware smart failover."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.models import ApiUsageEvent, Provider, ProviderApiKey
from app.providers.base import KeyValidationResult, ProviderCallError
from app.providers.registry import provider_registry
from app.security.auth import DEFAULT_USER_ID
from app.security.sanitizer import redact_secrets, validate_external_base_url
from app.security.vault import get_vault, mask_api_key


logger = logging.getLogger("nexus.key_manager")
T = TypeVar("T")

ENV_PROVIDER_MAPPING = {
    "gemini": ("gemini_api_key", "Gemini Env Key"),
    "openai": ("openai_api_key", "OpenAI Env Key"),
    "huggingface": ("hf_token", "Hugging Face Env Token"),
    "custom": ("custom_compat_api_key", "Custom Compatible Env Key"),
}

MAX_FAILOVER_ATTEMPTS = 3


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def resolve_raw_key(
    key_row: ProviderApiKey, app_settings: Settings | None = None
) -> str | None:
    """Resolve raw secret in backend memory only (vault or environment variable)."""
    cfg = app_settings or default_settings
    if key_row.source == "env":
        attr_name, _ = ENV_PROVIDER_MAPPING.get(key_row.provider, ("", ""))
        val = getattr(cfg, attr_name, "") if attr_name else ""
        return val.strip() or None
    vault = get_vault(cfg)
    return vault.get_key(key_row.id)


async def sync_env_keys(
    db: AsyncSession,
    app_settings: Settings | None = None,
    user_id: str = DEFAULT_USER_ID,
) -> None:
    """Register environment-configured keys as non-secret metadata rows (without copying raw keys into SQLite)."""
    cfg = app_settings or default_settings
    vault = get_vault(cfg)
    for provider_id, (attr_name, label) in ENV_PROVIDER_MAPPING.items():
        raw_val = (getattr(cfg, attr_name, "") or "").strip()
        if not raw_val:
            continue
        fp = vault.fingerprint(raw_val)
        existing_q = await db.execute(
            select(ProviderApiKey).where(
                ProviderApiKey.user_id == user_id,
                ProviderApiKey.provider == provider_id,
                ProviderApiKey.key_fingerprint == fp,
            )
        )
        if existing_q.scalar_one_or_none() is not None:
            continue

        base_url = None
        if provider_id == "custom" and cfg.custom_compat_base_url.strip():
            base_url = cfg.custom_compat_base_url.strip()

        row = ProviderApiKey(
            user_id=user_id,
            provider=provider_id,
            label=label,
            masked_key=mask_api_key(raw_val),
            key_fingerprint=fp,
            priority=10,
            is_enabled=True,
            status="awaiting_validation",
            status_detail="Imported from environment variable; click Validate to verify live access.",
            base_url=base_url,
            source="env",
        )
        db.add(row)
    await db.commit()


async def refresh_provider_summary(
    db: AsyncSession, provider_id: str, user_id: str = DEFAULT_USER_ID
) -> None:
    """Recompute Provider connection status strictly from its non-secret key pool."""
    res = await db.execute(select(Provider).where(Provider.id == provider_id))
    prov = res.scalar_one_or_none()
    if prov is None:
        return

    keys_res = await db.execute(
        select(ProviderApiKey).where(
            ProviderApiKey.user_id == user_id,
            ProviderApiKey.provider == provider_id,
        )
    )
    keys = list(keys_res.scalars().all())
    if not keys:
        prov.status = "awaiting_configuration"
        prov.last_error = None
        await db.commit()
        return

    now = _utcnow()
    enabled_keys = [k for k in keys if k.is_enabled]
    if not enabled_keys:
        prov.status = "disabled"
        prov.last_error = "All configured keys for this provider are disabled."
        await db.commit()
        return

    statuses = {k.status for k in enabled_keys}
    # Check active valid keys or cooled-down keys
    has_valid = any(
        k.status == "valid"
        or (k.status == "rate_limited" and _ensure_aware(k.cooldown_until) is not None and _ensure_aware(k.cooldown_until) <= now)
        for k in enabled_keys
    )
    if has_valid:
        prov.status = "connected"
        prov.last_error = None
    elif "rate_limited" in statuses:
        prov.status = "rate_limited"
        prov.last_error = "All enabled keys are currently in rate-limit cooldown."
    elif "quota_exhausted" in statuses:
        prov.status = "quota_exhausted"
        prov.last_error = "Your available API quota has been exhausted."
    elif "awaiting_validation" in statuses:
        prov.status = "awaiting_validation"
        prov.last_error = None
    elif "permission_denied" in statuses:
        prov.status = "permission_denied"
        prov.last_error = "Key lacks required API permissions."
    elif "provider_unavailable" in statuses:
        prov.status = "provider_unavailable"
        prov.last_error = "Provider endpoint unreachable during last check."
    else:
        prov.status = "invalid"
        prov.last_error = "Configured API key(s) failed validation."
    await db.commit()


async def validate_key_row(
    db: AsyncSession,
    key_row: ProviderApiKey,
    app_settings: Settings | None = None,
) -> KeyValidationResult:
    """Validate a stored key live against the official provider API and persist non-secret results."""
    cfg = app_settings or default_settings
    raw_key = resolve_raw_key(key_row, cfg)
    if not raw_key:
        key_row.status = "invalid"
        key_row.status_detail = "Key secret could not be decrypted or environment variable is missing."
        await db.commit()
        await refresh_provider_summary(db, key_row.provider, key_row.user_id)
        return KeyValidationResult(status="invalid", detail=key_row.status_detail)

    adapter = provider_registry.get(key_row.provider)
    result = await adapter.validate_key(raw_key, base_url=key_row.base_url)

    now = _utcnow()
    key_row.status = result.status
    key_row.status_detail = redact_secrets(result.detail)
    key_row.accessible_models_json = json.dumps(result.accessible_models)
    key_row.official_quota_info_json = json.dumps(result.official_quota_info)
    if result.account_group:
        key_row.account_group = result.account_group

    if result.status == "valid":
        key_row.last_validated_at = now
        key_row.cooldown_until = None
    elif result.status == "rate_limited":
        retry_s = int(result.official_quota_info.get("retry_after_seconds") or 30)
        key_row.cooldown_until = now + timedelta(seconds=retry_s)

    prov_res = await db.execute(select(Provider).where(Provider.id == key_row.provider))
    prov = prov_res.scalar_one_or_none()
    if prov is not None and result.status == "valid":
        prov.last_tested_at = now

    await db.commit()
    await refresh_provider_summary(db, key_row.provider, key_row.user_id)
    return result


async def add_api_key(
    db: AsyncSession,
    *,
    user_id: str,
    provider: str,
    label: str,
    raw_key: str,
    priority: int = 1,
    base_url: str | None = None,
    validate_now: bool = True,
    app_settings: Settings | None = None,
) -> tuple[ProviderApiKey, KeyValidationResult | None]:
    """Validate format, encrypt key in vault, save metadata row, and optionally run live validation."""
    if not provider_registry.has(provider):
        raise ValueError(f"Unsupported provider '{provider}'.")
    cfg = app_settings or default_settings
    adapter = provider_registry.get(provider)
    cleaned_key = raw_key.strip()
    fmt_ok, fmt_msg = adapter.check_key_format(cleaned_key)
    if not fmt_ok:
        raise ValueError(fmt_msg)

    safe_base_url: str | None = None
    if provider == "custom":
        if not base_url or not base_url.strip():
            raise ValueError("Custom compatible provider requires a valid Base URL.")
        safe_base_url = validate_external_base_url(
            base_url, allow_private=cfg.nexus_allow_private_compat_urls
        )

    vault = get_vault(cfg)
    fp = vault.fingerprint(cleaned_key)

    dup_q = await db.execute(
        select(ProviderApiKey).where(
            ProviderApiKey.user_id == user_id,
            ProviderApiKey.provider == provider,
            ProviderApiKey.key_fingerprint == fp,
        )
    )
    if dup_q.scalar_one_or_none() is not None:
        raise ValueError("This exact API key is already saved for this provider.")

    key_row = ProviderApiKey(
        user_id=user_id,
        provider=provider,
        label=label.strip()[:120] or f"{adapter.descriptor().display_name} Key",
        masked_key=mask_api_key(cleaned_key),
        key_fingerprint=fp,
        priority=max(1, min(999, priority)),
        is_enabled=True,
        status="awaiting_validation",
        status_detail=fmt_msg,
        base_url=safe_base_url,
        source="vault",
    )
    db.add(key_row)
    await db.flush()

    # Store encrypted secret strictly in .secrets.vault (never SQLite)
    vault.store_key(key_row.id, cleaned_key)
    await db.commit()
    await db.refresh(key_row)

    validation: KeyValidationResult | None = None
    if validate_now:
        validation = await validate_key_row(db, key_row, cfg)
    else:
        await refresh_provider_summary(db, provider, user_id)
    return key_row, validation


async def replace_or_update_key(
    db: AsyncSession,
    key_row: ProviderApiKey,
    *,
    label: str | None = None,
    priority: int | None = None,
    is_enabled: bool | None = None,
    raw_key: str | None = None,
    base_url: str | None = None,
    validate_now: bool = True,
    app_settings: Settings | None = None,
) -> tuple[ProviderApiKey, KeyValidationResult | None]:
    """Update key metadata or replace the encrypted secret in the vault."""
    cfg = app_settings or default_settings
    adapter = provider_registry.get(key_row.provider)
    if label is not None:
        key_row.label = label.strip()[:120] or key_row.label
    if priority is not None:
        key_row.priority = max(1, min(999, priority))
    if is_enabled is not None:
        key_row.is_enabled = is_enabled
    if base_url is not None and key_row.provider == "custom":
        key_row.base_url = validate_external_base_url(
            base_url, allow_private=cfg.nexus_allow_private_compat_urls
        )

    validation: KeyValidationResult | None = None
    if raw_key is not None and raw_key.strip():
        cleaned = raw_key.strip()
        fmt_ok, fmt_msg = adapter.check_key_format(cleaned)
        if not fmt_ok:
            raise ValueError(fmt_msg)
        vault = get_vault(cfg)
        new_fp = vault.fingerprint(cleaned)
        dup_q = await db.execute(
            select(ProviderApiKey).where(
                ProviderApiKey.user_id == key_row.user_id,
                ProviderApiKey.provider == key_row.provider,
                ProviderApiKey.key_fingerprint == new_fp,
                ProviderApiKey.id != key_row.id,
            )
        )
        if dup_q.scalar_one_or_none() is not None:
            raise ValueError("Another saved entry already stores this exact API key for this provider.")
        vault.store_key(key_row.id, cleaned)
        key_row.masked_key = mask_api_key(cleaned)
        key_row.key_fingerprint = new_fp
        key_row.source = "vault"
        key_row.status = "awaiting_validation"
        key_row.status_detail = "Key replaced; awaiting live validation."
        key_row.cooldown_until = None
        await db.commit()
        if validate_now:
            validation = await validate_key_row(db, key_row, cfg)
    else:
        await db.commit()
        await refresh_provider_summary(db, key_row.provider, key_row.user_id)

    await db.refresh(key_row)
    return key_row, validation


async def delete_api_key(
    db: AsyncSession,
    key_row: ProviderApiKey,
    app_settings: Settings | None = None,
) -> None:
    """Delete key from encrypted vault and remove metadata row from SQLite."""
    cfg = app_settings or default_settings
    provider_id = key_row.provider
    user_id = key_row.user_id
    if key_row.source == "vault":
        get_vault(cfg).delete_key(key_row.id)
    await db.delete(key_row)
    await db.commit()
    await refresh_provider_summary(db, provider_id, user_id)


def _is_key_eligible_for_model(key_row: ProviderApiKey, model_id: str) -> bool:
    """Check whether key has known restrictions against the requested model."""
    if not key_row.accessible_models_json:
        return True
    try:
        models = json.loads(key_row.accessible_models_json)
    except Exception:
        return True
    if not isinstance(models, list) or not models:
        return True
    # Hugging Face validation stores top trending warm models only; do not block valid unlisted HF repos
    if key_row.provider == "huggingface":
        return True
    if model_id in models:
        return True
    # Allow preview/alias matches if base prefix appears
    return any(m.startswith(model_id) or model_id.startswith(m) for m in models)


async def get_eligible_keys(
    db: AsyncSession,
    *,
    user_id: str,
    provider: str,
    model_id: str,
) -> tuple[list[ProviderApiKey], dict[str, Any]]:
    """Return enabled, validated, non-cooling-down keys ordered by priority, plus pool diagnostics."""
    now = _utcnow()
    res = await db.execute(
        select(ProviderApiKey)
        .where(ProviderApiKey.user_id == user_id, ProviderApiKey.provider == provider)
        .order_by(ProviderApiKey.priority.asc(), ProviderApiKey.local_error_count.asc(), ProviderApiKey.created_at.asc())
    )
    all_keys = list(res.scalars().all())

    # Clear expired cooldowns deterministically
    changed = False
    for k in all_keys:
        cd = _ensure_aware(k.cooldown_until)
        if k.status == "rate_limited" and cd is not None and cd <= now:
            k.status = "valid"
            k.cooldown_until = None
            k.status_detail = "Cooldown elapsed; key eligible again."
            changed = True
    if changed:
        await db.commit()

    eligible: list[ProviderApiKey] = []
    stats = {
        "total": len(all_keys),
        "enabled": 0,
        "disabled": 0,
        "valid": 0,
        "awaiting_validation": 0,
        "invalid": 0,
        "quota_exhausted": 0,
        "rate_limited": 0,
        "permission_denied": 0,
        "min_cooldown_seconds": None,
    }
    cooldowns: list[int] = []

    for k in all_keys:
        if not k.is_enabled:
            stats["disabled"] += 1
            continue
        stats["enabled"] += 1
        if k.status in stats:
            stats[k.status] += 1
        cd = _ensure_aware(k.cooldown_until)
        if k.status == "rate_limited" and cd and cd > now:
            cooldowns.append(max(1, int((cd - now).total_seconds())))
        if k.status == "valid" and _is_key_eligible_for_model(k, model_id):
            eligible.append(k)

    if cooldowns:
        stats["min_cooldown_seconds"] = min(cooldowns)
    return eligible, stats


async def _record_usage_event(
    db: AsyncSession,
    *,
    user_id: str,
    provider: str,
    model: str,
    key_row: ProviderApiKey | None,
    operation: str,
    status: str,
    usage_source: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    image_count: int = 0,
    estimated_cost_usd: float = 0.0,
    latency_ms: int = 0,
    retries: int = 0,
    cancelled: bool = False,
    error_code: str | None = None,
) -> None:
    event = ApiUsageEvent(
        user_id=user_id,
        provider=provider,
        model=model,
        api_key_id=key_row.id if key_row else None,
        key_label=key_row.label if key_row else None,
        operation=operation,
        status=status,
        usage_source=usage_source,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        image_count=image_count,
        estimated_cost_usd=estimated_cost_usd,
        latency_ms=latency_ms,
        retries=retries,
        cancelled=cancelled,
        error_code=error_code,
    )
    db.add(event)
    if key_row is not None:
        key_row.local_request_count += 1
        if status == "success":
            key_row.local_success_count += 1
        elif status == "error":
            key_row.local_error_count += 1
        key_row.local_input_tokens += input_tokens
        key_row.local_output_tokens += output_tokens
        key_row.local_image_count += image_count
        key_row.local_estimated_cost_usd = round(
            key_row.local_estimated_cost_usd + estimated_cost_usd, 6
        )
    await db.commit()


async def propagate_account_level_exhaustion(
    db: AsyncSession,
    *,
    user_id: str,
    provider: str,
    account_group: str | None,
    exclude_key_id: str,
) -> None:
    """Mark sibling keys belonging to the same organization/account exhausted when account quota is depleted."""
    if not account_group:
        return
    sib_q = await db.execute(
        select(ProviderApiKey).where(
            ProviderApiKey.user_id == user_id,
            ProviderApiKey.provider == provider,
            ProviderApiKey.account_group == account_group,
            ProviderApiKey.id != exclude_key_id,
        )
    )
    siblings = list(sib_q.scalars().all())
    if not siblings:
        return
    for sib in siblings:
        sib.status = "quota_exhausted"
        sib.status_detail = (
            f"Shared account/organization quota exhausted ({account_group}). "
            "Adding keys from the same account does not bypass account quota."
        )
    await db.commit()


def _raise_pool_exhausted_error(provider: str, stats: dict[str, Any]) -> None:
    display = provider_registry.get(provider).descriptor().display_name
    if stats["total"] == 0:
        raise ProviderCallError(
            "NO_KEY_CONFIGURED",
            f"No API key is configured for {display}. Add and validate an API key in Settings → API Key Manager.",
            http_status=400,
        )
    if stats["enabled"] == 0:
        raise ProviderCallError(
            "ALL_KEYS_DISABLED",
            f"All configured keys for {display} are disabled. Enable a key or add a new API key.",
            http_status=400,
        )
    if stats["awaiting_validation"] > 0 and stats["valid"] == 0 and stats["quota_exhausted"] == 0 and stats["rate_limited"] == 0:
        raise ProviderCallError(
            "KEYS_AWAITING_VALIDATION",
            f"{display} key(s) are awaiting validation. Open Settings → API Key Manager and click Validate before making requests.",
            http_status=400,
        )
    if stats["rate_limited"] > 0 and stats["quota_exhausted"] == 0 and stats["min_cooldown_seconds"]:
        wait_s = stats["min_cooldown_seconds"]
        raise ProviderCallError(
            "RATE_LIMITED",
            f"{display} keys are temporarily rate-limited. Retry in {wait_s}s or add another authorized account key.",
            http_status=429,
            retry_after_seconds=wait_s,
        )
    raise ProviderCallError(
        "ALL_KEYS_EXHAUSTED",
        "Your available API quota has been exhausted.",
        http_status=429,
    )


async def execute_with_failover(
    db: AsyncSession,
    *,
    user_id: str,
    provider: str,
    model_id: str,
    operation: str,
    runner: Callable[[str, ProviderApiKey], Awaitable[tuple[T, dict[str, Any]]]],
    is_image_dispatch: bool = False,
    app_settings: Settings | None = None,
) -> tuple[T, ProviderApiKey, dict[str, Any]]:
    """Run a provider operation using priority-ordered validated keys with strict safety & failover rules."""
    cfg = app_settings or default_settings
    eligible, stats = await get_eligible_keys(db, user_id=user_id, provider=provider, model_id=model_id)
    if not eligible:
        _raise_pool_exhausted_error(provider, stats)

    tried_ids: set[str] = set()
    attempts = 0
    last_err: ProviderCallError | None = None

    for key_row in eligible:
        if attempts >= MAX_FAILOVER_ATTEMPTS:
            break
        if key_row.id in tried_ids:
            continue
        tried_ids.add(key_row.id)

        raw_key = resolve_raw_key(key_row, cfg)
        if not raw_key:
            key_row.status = "invalid"
            key_row.status_detail = "Secret missing from encrypted vault."
            await db.commit()
            continue

        # Refresh check in case an earlier attempt marked sibling account_group exhausted
        await db.refresh(key_row)
        if key_row.status != "valid":
            continue

        attempts += 1
        t0 = time.monotonic()
        try:
            result, meta = await runner(raw_key, key_row)
            latency_ms = int((time.monotonic() - t0) * 1000)
            await _record_usage_event(
                db,
                user_id=user_id,
                provider=provider,
                model=model_id,
                key_row=key_row,
                operation=operation,
                status="success",
                usage_source=str(meta.get("usage_source", "local_estimate")),
                input_tokens=int(meta.get("input_tokens", 0) or 0),
                output_tokens=int(meta.get("output_tokens", 0) or 0),
                image_count=int(meta.get("image_count", 0) or 0),
                estimated_cost_usd=float(meta.get("estimated_cost_usd", 0.0) or 0.0),
                latency_ms=latency_ms,
                retries=attempts - 1,
            )
            await refresh_provider_summary(db, provider, user_id)
            meta["failover_attempts"] = attempts
            return result, key_row, meta

        except ProviderCallError as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            last_err = exc
            await _record_usage_event(
                db,
                user_id=user_id,
                provider=provider,
                model=model_id,
                key_row=key_row,
                operation=operation,
                status="error",
                usage_source="local_estimate",
                latency_ms=latency_ms,
                retries=attempts - 1,
                error_code=exc.error_code,
            )

            # Update failed key status deterministically
            if exc.key_status_update:
                key_row.status = exc.key_status_update
                key_row.status_detail = redact_secrets(exc.message)
                if exc.official_quota_info:
                    key_row.official_quota_info_json = json.dumps(exc.official_quota_info)
                if exc.key_status_update == "rate_limited":
                    cd_sec = exc.retry_after_seconds or 15
                    key_row.cooldown_until = _utcnow() + timedelta(seconds=cd_sec)
                await db.commit()

                # Detect shared account/org exhaustion and mark sibling keys honestly
                if exc.account_level_exhaustion and exc.key_status_update == "quota_exhausted" and key_row.account_group:
                    await propagate_account_level_exhaustion(
                        db,
                        user_id=user_id,
                        provider=provider,
                        account_group=key_row.account_group,
                        exclude_key_id=key_row.id,
                    )

            await refresh_provider_summary(db, provider, user_id)

            # CRITICAL: Never duplicate paid image requests if timeout makes outcome uncertain
            if is_image_dispatch and exc.uncertain_after_dispatch:
                raise exc

            if not exc.failover_eligible:
                raise exc

            # Bounded single retry for transient short rate-limit if no further eligible key exists
            remaining_eligible = [k for k in eligible if k.id not in tried_ids and k.status == "valid"]
            if not remaining_eligible and exc.retryable and (exc.retry_after_seconds or 0) <= 3 and attempts < MAX_FAILOVER_ATTEMPTS:
                await asyncio.sleep(exc.retry_after_seconds or 1)
                # Re-attempt same key once for transient 5xx/short throttle
                key_row.status = "valid"
                key_row.cooldown_until = None
                await db.commit()
                try:
                    t1 = time.monotonic()
                    result, meta = await runner(raw_key, key_row)
                    latency_ms2 = int((time.monotonic() - t1) * 1000)
                    await _record_usage_event(
                        db,
                        user_id=user_id,
                        provider=provider,
                        model=model_id,
                        key_row=key_row,
                        operation=operation,
                        status="success",
                        usage_source=str(meta.get("usage_source", "local_estimate")),
                        input_tokens=int(meta.get("input_tokens", 0) or 0),
                        output_tokens=int(meta.get("output_tokens", 0) or 0),
                        image_count=int(meta.get("image_count", 0) or 0),
                        estimated_cost_usd=float(meta.get("estimated_cost_usd", 0.0) or 0.0),
                        latency_ms=latency_ms2,
                        retries=attempts,
                    )
                    await refresh_provider_summary(db, provider, user_id)
                    meta["failover_attempts"] = attempts + 1
                    return result, key_row, meta
                except ProviderCallError as retry_exc:
                    last_err = retry_exc
                    if retry_exc.key_status_update:
                        key_row.status = retry_exc.key_status_update
                        key_row.status_detail = redact_secrets(retry_exc.message)
                        await db.commit()
                        await refresh_provider_summary(db, provider, user_id)

    # Re-evaluate pool exhaustion cleanly
    _, post_stats = await get_eligible_keys(db, user_id=user_id, provider=provider, model_id=model_id)
    if post_stats["valid"] == 0 and (post_stats["quota_exhausted"] > 0 or post_stats["invalid"] > 0 or post_stats["permission_denied"] > 0):
        raise ProviderCallError(
            "ALL_KEYS_EXHAUSTED",
            "Your available API quota has been exhausted.",
            http_status=429,
        )
    if last_err is not None:
        raise last_err
    _raise_pool_exhausted_error(provider, post_stats)
