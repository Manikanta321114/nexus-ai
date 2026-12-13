"""OpenAI provider plugin using official openai SDK and live validation."""

from __future__ import annotations

import asyncio
import base64
import io
from collections.abc import AsyncIterator
from typing import Any

import httpx
import openai
from openai import AsyncOpenAI

from app.providers.base import (
    BaseProviderAdapter,
    ChatResult,
    GeneratedImageArtifact,
    KeyValidationResult,
    ModelDescriptor,
    ProviderCallError,
    ProviderDescriptor,
    StreamChunk,
)
from app.providers.catalog import OPENAI_ASPECT_TO_SIZE, get_verified_openai_models
from app.security.sanitizer import redact_secrets, validate_external_base_url


OPENAI_MODELS_URL = "https://api.openai.com/v1/models"


def _extract_ratelimit_headers(headers: httpx.Headers | dict[str, Any] | None) -> dict[str, Any]:
    if not headers:
        return {}
    keys = [
        "x-ratelimit-limit-requests",
        "x-ratelimit-remaining-requests",
        "x-ratelimit-reset-requests",
        "x-ratelimit-limit-tokens",
        "x-ratelimit-remaining-tokens",
        "x-ratelimit-reset-tokens",
        "openai-organization",
    ]
    extracted = {k: headers.get(k) for k in keys if headers.get(k) is not None}
    extracted["official_quota_exposed"] = bool(
        any(k.startswith("x-ratelimit-") for k in extracted)
    )
    return extracted


def _parse_retry_after(headers: httpx.Headers | dict[str, Any] | None) -> int | None:
    if not headers:
        return None
    val = headers.get("retry-after") or headers.get("Retry-After")
    if not val:
        return None
    try:
        return max(1, int(float(str(val))))
    except ValueError:
        return None


def _map_openai_http_error(
    status_code: int, body: Any, headers: httpx.Headers | None = None
) -> ProviderCallError:
    err_obj = body.get("error", {}) if isinstance(body, dict) else {}
    code = str(err_obj.get("code") or "")
    msg = redact_secrets(str(err_obj.get("message") or body or ""))[:300]
    retry_after = _parse_retry_after(headers)
    rl_info = _extract_ratelimit_headers(headers)

    if status_code == 401 or code in ("invalid_api_key",):
        return ProviderCallError(
            "AUTH_INVALID",
            "OpenAI API key is invalid or revoked.",
            http_status=401,
            failover_eligible=True,
            key_status_update="invalid",
            official_quota_info=rl_info,
        )
    if status_code == 403:
        return ProviderCallError(
            "PERMISSION_DENIED",
            f"OpenAI denied access ({msg}). Note: GPT Image models may require API Organization Verification.",
            http_status=403,
            failover_eligible=True,
            key_status_update="permission_denied",
            official_quota_info=rl_info,
        )
    if code == "moderation_blocked":
        mod_details = err_obj.get("moderation_details") or {}
        stage = mod_details.get("moderation_stage", "input/output")
        return ProviderCallError(
            "MODERATION_BLOCKED",
            f"OpenAI moderation blocked this request (stage: {stage}). Revise your prompt or reference image to comply with usage policies.",
            http_status=400,
        )
    if status_code == 429:
        if code == "insufficient_quota" or "quota" in msg.lower() or "billing" in msg.lower():
            return ProviderCallError(
                "QUOTA_EXHAUSTED",
                "OpenAI account credits or quota exhausted for this key/organization.",
                http_status=429,
                failover_eligible=True,
                key_status_update="quota_exhausted",
                account_level_exhaustion=True,
                official_quota_info=rl_info,
            )
        return ProviderCallError(
            "RATE_LIMITED",
            "OpenAI rate limit reached (slow down). Respecting cooldown.",
            http_status=429,
            retryable=True,
            failover_eligible=True,
            retry_after_seconds=retry_after or 15,
            key_status_update="rate_limited",
            official_quota_info=rl_info,
        )
    if status_code == 404:
        return ProviderCallError(
            "MODEL_NOT_FOUND",
            f"OpenAI model not found or inaccessible: {msg}",
            http_status=404,
        )
    if status_code == 400:
        return ProviderCallError(
            "UNSUPPORTED_PARAMETER",
            f"OpenAI rejected request parameters: {msg}",
            http_status=400,
        )
    if status_code >= 500:
        return ProviderCallError(
            "PROVIDER_UNAVAILABLE",
            "OpenAI API is temporarily unavailable.",
            http_status=503,
            retryable=True,
            failover_eligible=True,
            key_status_update="provider_unavailable",
        )
    return ProviderCallError("PROVIDER_ERROR", f"OpenAI error ({status_code}): {msg}", http_status=502)


class OpenAIProviderAdapter(BaseProviderAdapter):
    """Official OpenAI API adapter."""

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="openai",
            display_name="OpenAI",
            billing_tier="paid_only",
            free_tier_summary="No free API tier. OpenAI API requires prepaid credits (ChatGPT Plus/Pro does not cover API usage).",
            paid_only_summary="All GPT-6 / GPT-5 text models and GPT-Image-2.5 / 2.6 models are pay-as-you-go. Image models may require Organization Verification.",
            key_prefix_hint="sk-...",
            revocation_url="https://platform.openai.com/api-keys",
            docs_url="https://developers.openai.com/api/docs",
            supports_custom_base_url=False,
            supports_live_model_discovery=True,
            supports_chat=True,
            supports_image_generation=True,
            supports_image_edit=True,
        )

    def catalog_models(self) -> list[ModelDescriptor]:
        return get_verified_openai_models()

    def check_key_format(self, api_key: str) -> tuple[bool, str]:
        cleaned = api_key.strip()
        if len(cleaned) < 20 or any(c.isspace() for c in cleaned):
            return False, "OpenAI API keys must be at least 20 characters with no whitespace."
        if not cleaned.startswith("sk-"):
            return False, "OpenAI API keys must start with 'sk-'."
        return True, "Format looks valid; verifying live with OpenAI API."

    async def validate_key(self, api_key: str, base_url: str | None = None) -> KeyValidationResult:
        ok, msg = self.check_key_format(api_key)
        if not ok:
            return KeyValidationResult(status="invalid", detail=msg)

        headers = {"Authorization": f"Bearer {api_key.strip()}"}
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                resp = await client.get(OPENAI_MODELS_URL, headers=headers)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            return KeyValidationResult(
                status="provider_unavailable",
                detail=f"Network error contacting OpenAI API: {redact_secrets(str(exc))}",
            )

        rl_info = _extract_ratelimit_headers(resp.headers)
        org_id = resp.headers.get("openai-organization")
        account_group = f"openai_org:{org_id}" if org_id else None

        if resp.status_code != 200:
            try:
                body = resp.json()
            except Exception:
                body = resp.text
            err = _map_openai_http_error(resp.status_code, body, resp.headers)
            return KeyValidationResult(
                status=err.key_status_update or "invalid",
                detail=err.message,
                official_quota_info=rl_info,
                account_group=account_group,
            )

        data = resp.json()
        models = [str(m.get("id")) for m in data.get("data", []) if m.get("id")]
        if not rl_info.get("official_quota_exposed"):
            rl_info["note"] = "OpenAI /v1/models verified auth & organization; dollar balance is managed in platform.openai.com Billing."
        return KeyValidationResult(
            status="valid",
            detail=f"Authenticated with OpenAI API. {len(models)} models accessible.",
            accessible_models=models,
            official_quota_info=rl_info,
            account_group=account_group,
        )

    def _build_messages(
        self, messages: list[dict[str, Any]], system_prompt: str | None
    ) -> list[dict[str, Any]]:
        payload: list[dict[str, Any]] = []
        if system_prompt:
            payload.append({"role": "system", "content": system_prompt})
        for msg in messages:
            role = msg.get("role", "user")
            text = (msg.get("content") or "").strip()
            imgs = msg.get("images", [])
            if imgs and role == "user":
                parts: list[dict[str, Any]] = []
                if text:
                    parts.append({"type": "text", "text": text})
                for att in imgs:
                    b64 = base64.b64encode(att["bytes"]).decode("utf-8")
                    mime = att.get("mime_type", "image/png")
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                payload.append({"role": role, "content": parts})
            else:
                payload.append({"role": role, "content": text})
        return payload

    def _map_sdk_exception(self, exc: Exception, *, after_image_dispatch: bool = False) -> ProviderCallError:
        if isinstance(exc, ProviderCallError):
            return exc
        if isinstance(exc, (openai.APITimeoutError, TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
            if after_image_dispatch:
                return ProviderCallError(
                    "GENERATION_TIMEOUT_UNCERTAIN",
                    "Image request timed out waiting for OpenAI. To avoid duplicate paid charges, NEXUS AI did not auto-retry.",
                    http_status=504,
                    retryable=False,
                    failover_eligible=False,
                    uncertain_after_dispatch=True,
                )
            return ProviderCallError(
                "TIMEOUT",
                "OpenAI request timed out.",
                http_status=504,
                retryable=True,
                failover_eligible=True,
            )
        if isinstance(exc, openai.APIStatusError):
            headers = getattr(exc.response, "headers", None) if exc.response is not None else None
            return _map_openai_http_error(exc.status_code, exc.body, headers)
        return ProviderCallError(
            "NETWORK_ERROR",
            f"OpenAI connection error: {redact_secrets(str(exc))[:240]}",
            http_status=502,
            retryable=not after_image_dispatch,
            failover_eligible=not after_image_dispatch,
            uncertain_after_dispatch=after_image_dispatch,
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
        client = AsyncOpenAI(api_key=api_key.strip(), timeout=90.0, max_retries=0)
        payload = self._build_messages(messages, system_prompt)
        try:
            resp = await client.chat.completions.create(
                model=model_id,
                messages=payload,
                temperature=temperature,
            )
        except Exception as exc:
            raise self._map_sdk_exception(exc) from exc
        finally:
            await client.close()

        text = resp.choices[0].message.content or "" if resp.choices else ""
        usage = resp.usage
        return ChatResult(
            text=text,
            input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0,
            output_tokens=int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0,
            usage_source="provider_reported" if usage else "local_estimate",
            finish_reason=resp.choices[0].finish_reason or "stop" if resp.choices else "stop",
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
        client = AsyncOpenAI(api_key=api_key.strip(), timeout=90.0, max_retries=0)
        payload = self._build_messages(messages, system_prompt)
        in_tok = 0
        out_tok = 0
        has_usage = False
        try:
            stream = await client.chat.completions.create(
                model=model_id,
                messages=payload,
                temperature=temperature,
                stream=True,
                stream_options={"include_usage": True},
            )
            async for chunk in stream:
                if cancel_event and cancel_event.is_set():
                    break
                if chunk.choices:
                    delta = chunk.choices[0].delta.content or ""
                    if delta:
                        yield StreamChunk(delta_text=delta)
                if getattr(chunk, "usage", None):
                    has_usage = True
                    in_tok = int(getattr(chunk.usage, "prompt_tokens", 0) or 0)
                    out_tok = int(getattr(chunk.usage, "completion_tokens", 0) or 0)
            yield StreamChunk(
                done=True,
                input_tokens=in_tok,
                output_tokens=out_tok,
                usage_source="provider_reported" if has_usage else "local_estimate",
            )
        except Exception as exc:
            raise self._map_sdk_exception(exc) from exc
        finally:
            await client.close()

    async def _decode_image_response(self, resp: Any) -> list[GeneratedImageArtifact]:
        artifacts: list[GeneratedImageArtifact] = []
        usage = getattr(resp, "usage", None)
        in_tok = int(getattr(usage, "input_tokens", 0) or 0) if usage else 0
        out_tok = int(getattr(usage, "output_tokens", 0) or 0) if usage else 0

        for item in getattr(resp, "data", None) or []:
            b64 = getattr(item, "b64_json", None)
            if b64:
                raw = base64.b64decode(b64)
            elif getattr(item, "url", None):
                safe_img_url = validate_external_base_url(str(item.url), allow_private=False)
                async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as http:
                    r = await http.get(safe_img_url)
                    r.raise_for_status()
                    raw = r.content
            else:
                continue
            artifacts.append(
                GeneratedImageArtifact(
                    image_bytes=raw,
                    mime_type="image/png",
                    revised_prompt=getattr(item, "revised_prompt", None),
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    usage_source="provider_reported" if usage else "local_estimate",
                )
            )
        if not artifacts:
            raise ProviderCallError("NO_IMAGE_RETURNED", "OpenAI returned no image data.", http_status=502)
        return artifacts

    async def generate_image(
        self,
        api_key: str,
        model_id: str,
        prompt: str,
        *,
        negative_prompt: str | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        size: str | None = None,
        quality: str | None = None,
        thinking_level: str | None = None,
        background: str | None = None,
        num_images: int = 1,
        base_url: str | None = None,
    ) -> list[GeneratedImageArtifact]:
        client = AsyncOpenAI(api_key=api_key.strip(), timeout=180.0, max_retries=0)
        resolved_size = size or OPENAI_ASPECT_TO_SIZE.get(aspect_ratio or "", "auto")
        kwargs: dict[str, Any] = {
            "model": model_id,
            "prompt": prompt,
            "n": max(1, min(4, num_images)),
            "size": resolved_size,
        }
        if quality:
            kwargs["quality"] = quality
        if background:
            kwargs["background"] = background
        try:
            resp = await client.images.generate(**kwargs)
            return await self._decode_image_response(resp)
        except Exception as exc:
            raise self._map_sdk_exception(exc, after_image_dispatch=True) from exc
        finally:
            await client.close()

    async def edit_image(
        self,
        api_key: str,
        model_id: str,
        prompt: str,
        reference_images: list[tuple[bytes, str]],
        *,
        negative_prompt: str | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        size: str | None = None,
        quality: str | None = None,
        thinking_level: str | None = None,
        background: str | None = None,
        num_images: int = 1,
        base_url: str | None = None,
    ) -> list[GeneratedImageArtifact]:
        client = AsyncOpenAI(api_key=api_key.strip(), timeout=180.0, max_retries=0)
        resolved_size = size or OPENAI_ASPECT_TO_SIZE.get(aspect_ratio or "", "auto")
        files: list[tuple[str, bytes, str]] = []
        for idx, (img_bytes, mime) in enumerate(reference_images):
            ext = "png" if "png" in mime else ("webp" if "webp" in mime else "jpg")
            files.append((f"ref_{idx}.{ext}", img_bytes, mime))

        kwargs: dict[str, Any] = {
            "model": model_id,
            "image": files if len(files) > 1 else files[0],
            "prompt": prompt,
            "n": max(1, min(4, num_images)),
            "size": resolved_size,
        }
        if quality:
            kwargs["quality"] = quality
        if background:
            kwargs["background"] = background
        try:
            resp = await client.images.edit(**kwargs)
            return await self._decode_image_response(resp)
        except Exception as exc:
            raise self._map_sdk_exception(exc, after_image_dispatch=True) from exc
        finally:
            await client.close()
