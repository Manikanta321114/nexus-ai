"""OpenAI-compatible custom provider plugin (e.g. OpenRouter, Groq, Together)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import openai
from openai import AsyncOpenAI

from app.config import settings as default_settings
from app.providers.base import (
    BaseProviderAdapter,
    ChatResult,
    KeyValidationResult,
    ModelDescriptor,
    ProviderCallError,
    ProviderDescriptor,
    StreamChunk,
)
from app.security.sanitizer import redact_secrets, validate_external_base_url


class CompatibleProviderAdapter(BaseProviderAdapter):
    """Modular adapter for any OpenAI-compatible chat provider configured by the user."""

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="custom",
            display_name="OpenAI-Compatible Provider",
            billing_tier="custom",
            free_tier_summary="Depends entirely on the external endpoint configured (e.g., OpenRouter, Groq, Together). NEXUS AI never assumes a custom endpoint is free.",
            paid_only_summary="Standard pay-as-you-go or provider-specific developer quotas apply.",
            key_prefix_hint="sk-... / gsk_... / or-...",
            revocation_url="https://openrouter.ai/keys",
            docs_url="https://openrouter.ai/docs",
            supports_custom_base_url=True,
            supports_live_model_discovery=True,
            supports_chat=True,
            supports_image_generation=False,
            supports_image_edit=False,
        )

    def catalog_models(self) -> list[ModelDescriptor]:
        # Custom providers dynamically populate models via live /models endpoint on validation
        return []

    def check_key_format(self, api_key: str) -> tuple[bool, str]:
        cleaned = api_key.strip()
        if len(cleaned) < 10 or any(c.isspace() for c in cleaned):
            return False, "API key must be at least 10 characters with no whitespace."
        return True, "Format valid; validating live with custom base URL."

    def _safe_url(self, base_url: str | None) -> str:
        raw = (base_url or default_settings.custom_compat_base_url).strip()
        if not raw:
            raise ProviderCallError(
                "MISSING_BASE_URL",
                "A Base URL (e.g. https://openrouter.ai/api/v1) is required for custom compatible providers.",
                http_status=400,
            )
        try:
            return validate_external_base_url(
                raw, allow_private=default_settings.nexus_allow_private_compat_urls
            )
        except ValueError as exc:
            raise ProviderCallError("INVALID_BASE_URL", str(exc), http_status=400) from exc

    async def validate_key(self, api_key: str, base_url: str | None = None) -> KeyValidationResult:
        ok, msg = self.check_key_format(api_key)
        if not ok:
            return KeyValidationResult(status="invalid", detail=msg)
        try:
            safe_url = self._safe_url(base_url)
        except ProviderCallError as exc:
            return KeyValidationResult(status="invalid", detail=exc.message)

        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                resp = await client.get(
                    f"{safe_url}/models",
                    headers={"Authorization": f"Bearer {api_key.strip()}"},
                )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            return KeyValidationResult(
                status="provider_unavailable",
                detail=f"Network error contacting '{safe_url}': {redact_secrets(str(exc))}",
            )

        if resp.status_code == 401:
            return KeyValidationResult(status="invalid", detail="Custom provider rejected credentials (401).")
        if resp.status_code == 402:
            return KeyValidationResult(status="quota_exhausted", detail="Custom provider returned 402 Payment Required.")
        if resp.status_code == 403:
            return KeyValidationResult(status="permission_denied", detail="Custom provider denied access (403).")
        if resp.status_code == 429:
            return KeyValidationResult(status="rate_limited", detail="Custom provider rate limited validation (429).")
        if resp.status_code != 200:
            return KeyValidationResult(
                status="provider_unavailable",
                detail=f"Endpoint returned HTTP {resp.status_code}.",
            )

        data = resp.json()
        models = [str(m.get("id")) for m in data.get("data", []) if m.get("id")][:60]
        return KeyValidationResult(
            status="valid",
            detail=f"Authenticated against {safe_url}. Discovered {len(models)} models.",
            accessible_models=models,
            official_quota_info={"official_quota_exposed": False, "base_url": safe_url},
        )

    def _map_compat_exception(self, exc: Exception) -> ProviderCallError:
        if isinstance(exc, ProviderCallError):
            return exc
        if isinstance(exc, openai.APIStatusError):
            if exc.status_code == 401:
                return ProviderCallError(
                    "AUTH_INVALID",
                    "Custom provider rejected API key.",
                    http_status=401,
                    failover_eligible=True,
                    key_status_update="invalid",
                )
            if exc.status_code == 402:
                return ProviderCallError(
                    "QUOTA_EXHAUSTED",
                    "Custom provider credits exhausted (402).",
                    http_status=402,
                    failover_eligible=True,
                    key_status_update="quota_exhausted",
                )
            if exc.status_code == 403:
                return ProviderCallError(
                    "PERMISSION_DENIED",
                    "Custom provider denied access (403).",
                    http_status=403,
                    failover_eligible=True,
                    key_status_update="permission_denied",
                )
            if exc.status_code == 429:
                return ProviderCallError(
                    "RATE_LIMITED",
                    "Custom provider rate limited.",
                    http_status=429,
                    retryable=True,
                    failover_eligible=True,
                    retry_after_seconds=15,
                    key_status_update="rate_limited",
                )
            return ProviderCallError(
                "PROVIDER_ERROR",
                redact_secrets(str(exc))[:240],
                http_status=502,
            )
        if isinstance(exc, (openai.APITimeoutError, TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
            return ProviderCallError(
                "TIMEOUT",
                "Custom provider request timed out.",
                http_status=504,
                retryable=True,
                failover_eligible=True,
            )
        return ProviderCallError(
            "NETWORK_ERROR",
            redact_secrets(str(exc))[:240],
            http_status=502,
            retryable=True,
            failover_eligible=True,
        )

    async def chat_complete(
        self,
        api_key: str,
        model_id: str,
        messages: list[dict[str, Any]],
        *,
        system_prompt: str | None = None,
        temperature: float = 0.7,
        base_url: str | None = None,
    ) -> ChatResult:
        safe_url = self._safe_url(base_url)
        client = AsyncOpenAI(api_key=api_key.strip(), base_url=safe_url, timeout=90.0, max_retries=0)
        payload = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
            {"role": m.get("role", "user"), "content": m.get("content", "")} for m in messages
        ]
        try:
            resp = await client.chat.completions.create(model=model_id, messages=payload, temperature=temperature)
        except Exception as exc:
            raise self._map_compat_exception(exc) from exc
        finally:
            await client.close()

        text = resp.choices[0].message.content or "" if resp.choices else ""
        usage = getattr(resp, "usage", None)
        return ChatResult(
            text=text,
            input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0,
            output_tokens=int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0,
            usage_source="provider_reported" if usage else "local_estimate",
        )

    async def chat_stream(
        self,
        api_key: str,
        model_id: str,
        messages: list[dict[str, Any]],
        *,
        system_prompt: str | None = None,
        temperature: float = 0.7,
        base_url: str | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[StreamChunk]:
        safe_url = self._safe_url(base_url)
        client = AsyncOpenAI(api_key=api_key.strip(), base_url=safe_url, timeout=90.0, max_retries=0)
        payload = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
            {"role": m.get("role", "user"), "content": m.get("content", "")} for m in messages
        ]
        try:
            stream = await client.chat.completions.create(
                model=model_id, messages=payload, temperature=temperature, stream=True
            )
            async for chunk in stream:
                if cancel_event and cancel_event.is_set():
                    break
                if chunk.choices:
                    delta = chunk.choices[0].delta.content or ""
                    if delta:
                        yield StreamChunk(delta_text=delta)
            yield StreamChunk(done=True, usage_source="local_estimate")
        except Exception as exc:
            raise self._map_compat_exception(exc) from exc
        finally:
            await client.close()
