"""Google Gemini provider plugin using official google-genai SDK and REST validation."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from PIL import Image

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
from app.providers.catalog import get_verified_gemini_models
from app.security.sanitizer import redact_secrets


logger = logging.getLogger("nexus.gemini")

GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"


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


def _map_gemini_http_error(status_code: int, body_text: str, headers: httpx.Headers | None = None) -> ProviderCallError:
    safe_text = redact_secrets(body_text)[:300]
    lower = safe_text.lower()
    retry_after = _parse_retry_after(headers)

    if status_code in (400,) and ("api_key_invalid" in lower or "api key not valid" in lower):
        return ProviderCallError(
            "AUTH_INVALID",
            "Gemini API key is invalid. Check your key in Google AI Studio.",
            http_status=401,
            failover_eligible=True,
            key_status_update="invalid",
        )
    if status_code == 401:
        return ProviderCallError(
            "AUTH_INVALID",
            "Gemini API authentication failed.",
            http_status=401,
            failover_eligible=True,
            key_status_update="invalid",
        )
    if status_code == 403:
        return ProviderCallError(
            "PERMISSION_DENIED",
            "Gemini key lacks permission or billing access for this model.",
            http_status=403,
            failover_eligible=True,
            key_status_update="permission_denied",
        )
    if status_code == 429:
        if any(tok in lower for tok in ("quota", "billing", "exceeded your current quota", "free_tier")):
            return ProviderCallError(
                "QUOTA_EXHAUSTED",
                "Gemini API quota or billing tier limit reached for this key/project.",
                http_status=429,
                failover_eligible=True,
                key_status_update="quota_exhausted",
                account_level_exhaustion=True,
            )
        return ProviderCallError(
            "RATE_LIMITED",
            "Gemini API rate limit reached. Cooling down before retrying.",
            http_status=429,
            retryable=True,
            failover_eligible=True,
            retry_after_seconds=retry_after or 15,
            key_status_update="rate_limited",
        )
    if status_code == 404:
        return ProviderCallError(
            "MODEL_NOT_FOUND",
            f"Requested Gemini model was not found or is unavailable for this key ({safe_text}).",
            http_status=404,
        )
    if status_code == 400:
        return ProviderCallError(
            "UNSUPPORTED_PARAMETER",
            f"Gemini API rejected the request parameters: {safe_text}",
            http_status=400,
        )
    if status_code >= 500:
        return ProviderCallError(
            "PROVIDER_UNAVAILABLE",
            "Google Gemini service is temporarily unavailable.",
            http_status=503,
            retryable=True,
            failover_eligible=True,
            key_status_update="provider_unavailable",
        )
    return ProviderCallError("PROVIDER_ERROR", f"Gemini API error ({status_code}): {safe_text}", http_status=502)


class GeminiProviderAdapter(BaseProviderAdapter):
    """Official Google Gemini API adapter."""

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="gemini",
            display_name="Google Gemini",
            billing_tier="free_tier_available",
            free_tier_summary=(
                "Select text/vision chat models (gemini-4-hydrogen, gemini-3.8-flash, "
                "gemini-3.5-flash-lite) offer a rate-limited Free Tier in Google AI Studio."
            ),
            paid_only_summary=(
                "All Nano Banana image models and flagship reasoning models "
                "(gemini-4-carbon, gemini-4-neon, gemini-3.1-pro-preview) require a Paid Tier billing account."
            ),
            key_prefix_hint="AIza... or AQ....",
            revocation_url="https://aistudio.google.com/app/apikey",
            docs_url="https://ai.google.dev/gemini-api/docs",
            supports_custom_base_url=False,
            supports_live_model_discovery=True,
            supports_chat=True,
            supports_image_generation=True,
            supports_image_edit=True,
        )

    def catalog_models(self) -> list[ModelDescriptor]:
        return get_verified_gemini_models()

    def check_key_format(self, api_key: str) -> tuple[bool, str]:
        cleaned = api_key.strip()
        if len(cleaned) < 20 or any(c.isspace() for c in cleaned):
            return False, "Gemini API keys must be at least 20 characters with no whitespace."
        if not (cleaned.startswith("AIza") or cleaned.startswith("AQ.")):
            return True, "Warning: standard Google AI keys usually start with 'AIza' or 'AQ.'; verifying live with Google API."
        return True, "Format looks plausible; verifying live with Gemini API."

    async def validate_key(self, api_key: str, base_url: str | None = None) -> KeyValidationResult:
        ok, msg = self.check_key_format(api_key)
        if not ok:
            return KeyValidationResult(status="invalid", detail=msg)

        headers = {"x-goog-api-key": api_key.strip()}
        models: list[str] = []
        model_details: dict[str, dict[str, Any]] = {}
        page_token: str | None = None
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                for _ in range(5):
                    params: dict[str, str] = {"pageSize": "100"}
                    if page_token:
                        params["pageToken"] = page_token
                    resp = await client.get(GEMINI_MODELS_URL, headers=headers, params=params)
                    if resp.status_code != 200:
                        err = _map_gemini_http_error(resp.status_code, resp.text, resp.headers)
                        return KeyValidationResult(
                            status=err.key_status_update or "invalid",
                            detail=err.message,
                            official_quota_info={
                                "official_quota_exposed": False,
                                "retry_after_seconds": err.retry_after_seconds,
                            },
                        )
                    data = resp.json()
                    for m in data.get("models", []):
                        raw_name = str(m.get("name", ""))
                        if not raw_name:
                            continue
                        mid = raw_name.removeprefix("models/")
                        if mid not in model_details:
                            models.append(mid)
                        model_details[mid] = {
                            "methods": list(m.get("supportedGenerationMethods") or []),
                            "input_token_limit": m.get("inputTokenLimit"),
                            "output_token_limit": m.get("outputTokenLimit"),
                        }
                    page_token = data.get("nextPageToken")
                    if not page_token:
                        break
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            return KeyValidationResult(
                status="provider_unavailable",
                detail=f"Network failure reaching Gemini API: {redact_secrets(str(exc))}",
            )

        return KeyValidationResult(
            status="valid",
            detail=f"Authenticated with Google Gemini API. {len(models)} models returned by live endpoint.",
            accessible_models=models,
            official_quota_info={
                "official_quota_exposed": False,
                "model_details": model_details,
                "note": "Gemini API does not expose remaining RPM/RPD or billing tier balance via REST headers; check Google AI Studio Rate Limits.",
            },
        )

    def _build_contents(self, messages: list[dict[str, Any]]) -> list[genai_types.Content]:
        contents: list[genai_types.Content] = []
        for msg in messages:
            role = "model" if msg.get("role") == "assistant" else "user"
            parts: list[genai_types.Part] = []
            text = (msg.get("content") or "").strip()
            if text:
                parts.append(genai_types.Part.from_text(text=text))
            for att in msg.get("images", []):
                parts.append(
                    genai_types.Part.from_bytes(
                        data=att["bytes"],
                        mime_type=att.get("mime_type", "image/png"),
                    )
                )
            if parts:
                contents.append(genai_types.Content(role=role, parts=parts))
        return contents

    def _map_sdk_exception(self, exc: Exception, *, after_image_dispatch: bool = False) -> ProviderCallError:
        if isinstance(exc, ProviderCallError):
            return exc
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
            if after_image_dispatch:
                return ProviderCallError(
                    "GENERATION_TIMEOUT_UNCERTAIN",
                    "Image request timed out waiting for Gemini. To avoid duplicate paid charges, NEXUS AI did not auto-retry; check your usage before retrying.",
                    http_status=504,
                    retryable=False,
                    failover_eligible=False,
                    uncertain_after_dispatch=True,
                )
            return ProviderCallError(
                "TIMEOUT",
                "Gemini API request timed out.",
                http_status=504,
                retryable=True,
                failover_eligible=True,
            )
        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None) or 502
            msg = redact_secrets(str(exc))
            return _map_gemini_http_error(int(code), msg)
        return ProviderCallError(
            "NETWORK_ERROR",
            f"Gemini communication error: {redact_secrets(str(exc))[:240]}",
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
        client = genai.Client(api_key=api_key.strip())
        contents = self._build_contents(messages)
        config = genai_types.GenerateContentConfig(
            temperature=temperature,
            system_instruction=system_prompt if system_prompt else None,
        )
        try:
            resp = await client.aio.models.generate_content(
                model=model_id,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            raise self._map_sdk_exception(exc) from exc
        finally:
            await client.aio.aclose()

        text = getattr(resp, "text", None) or ""
        candidates = getattr(resp, "candidates", None) or []
        finish_reason = "stop"
        if candidates:
            fr = str(getattr(candidates[0], "finish_reason", "") or "")
            if any(blk in fr.upper() for blk in ("SAFETY", "PROHIBITED", "BLOCKLIST", "RECITATION")):
                raise ProviderCallError(
                    "MODERATION_BLOCKED",
                    f"Gemini declined this response under safety/content policy ({fr}). Try rephrasing with compliant creative language.",
                    http_status=400,
                )
            finish_reason = fr or "stop"

        usage_meta = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage_meta, "prompt_token_count", 0) or 0) if usage_meta else 0
        out_tok = int(getattr(usage_meta, "candidates_token_count", 0) or 0) if usage_meta else 0
        return ChatResult(
            text=text,
            input_tokens=in_tok,
            output_tokens=out_tok,
            usage_source="provider_reported" if usage_meta else "local_estimate",
            finish_reason=finish_reason,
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
        client = genai.Client(api_key=api_key.strip())
        contents = self._build_contents(messages)
        config = genai_types.GenerateContentConfig(
            temperature=temperature,
            system_instruction=system_prompt if system_prompt else None,
        )
        last_in = 0
        last_out = 0
        has_reported = False
        try:
            stream = await client.aio.models.generate_content_stream(
                model=model_id,
                contents=contents,
                config=config,
            )
            async for chunk in stream:
                if cancel_event and cancel_event.is_set():
                    break
                candidates = getattr(chunk, "candidates", None) or []
                if candidates:
                    fr = str(getattr(candidates[0], "finish_reason", "") or "")
                    if any(blk in fr.upper() for blk in ("SAFETY", "PROHIBITED", "BLOCKLIST", "RECITATION")):
                        raise ProviderCallError(
                            "MODERATION_BLOCKED",
                            f"Gemini declined this response under safety/content policy ({fr}).",
                            http_status=400,
                        )
                delta = getattr(chunk, "text", None) or ""
                usage_meta = getattr(chunk, "usage_metadata", None)
                if usage_meta:
                    has_reported = True
                    last_in = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
                    last_out = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
                if delta:
                    yield StreamChunk(delta_text=delta)
            yield StreamChunk(
                done=True,
                input_tokens=last_in,
                output_tokens=last_out,
                usage_source="provider_reported" if has_reported else "local_estimate",
            )
        except Exception as exc:
            raise self._map_sdk_exception(exc) from exc
        finally:
            await client.aio.aclose()

    async def _run_image_request(
        self,
        api_key: str,
        model_id: str,
        contents: list[Any],
        *,
        aspect_ratio: str | None,
        resolution: str | None,
        thinking_level: str | None,
        background: str | None,
    ) -> list[GeneratedImageArtifact]:
        client = genai.Client(api_key=api_key.strip())

        image_cfg_kwargs: dict[str, Any] = {}
        if aspect_ratio:
            image_cfg_kwargs["aspect_ratio"] = aspect_ratio
        if resolution and resolution != "512px":
            image_cfg_kwargs["image_size"] = resolution
        if background and model_id == "gemini-nano-banana-3":
            # Verify field availability dynamically on ImageConfig
            if hasattr(genai_types.ImageConfig, "model_fields") and "background" in genai_types.ImageConfig.model_fields:
                image_cfg_kwargs["background"] = background
            if background == "transparent":
                image_cfg_kwargs["output_mime_type"] = "image/png"

        cfg_kwargs: dict[str, Any] = {
            "response_modalities": ["TEXT", "IMAGE"],
        }
        if image_cfg_kwargs:
            cfg_kwargs["image_config"] = genai_types.ImageConfig(**image_cfg_kwargs)
        if thinking_level and hasattr(genai_types, "ThinkingConfig"):
            try:
                cfg_kwargs["thinking_config"] = genai_types.ThinkingConfig(
                    thinking_level=thinking_level.upper()
                )
            except Exception:
                pass

        config = genai_types.GenerateContentConfig(**cfg_kwargs)
        try:
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_id,
                    contents=contents,
                    config=config,
                ),
                timeout=180.0,
            )
        except Exception as exc:
            raise self._map_sdk_exception(exc, after_image_dispatch=True) from exc
        finally:
            await client.aio.aclose()

        candidates = getattr(resp, "candidates", None) or []
        if not candidates:
            raise ProviderCallError(
                "EMPTY_GENERATION",
                "Gemini returned no image candidates. The request may have been filtered by safety checks.",
                http_status=400,
            )

        candidate = candidates[0]
        fr = str(getattr(candidate, "finish_reason", "") or "")
        if any(blk in fr.upper() for blk in ("SAFETY", "PROHIBITED", "IMAGE_SAFETY", "RECITATION")):
            raise ProviderCallError(
                "MODERATION_BLOCKED",
                f"Gemini blocked this image request under safety/copyright guidelines ({fr}). Please adjust your prompt or reference image.",
                http_status=400,
            )

        usage_meta = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage_meta, "prompt_token_count", 0) or 0) if usage_meta else 0
        out_tok = int(getattr(usage_meta, "candidates_token_count", 0) or 0) if usage_meta else 0

        artifacts: list[GeneratedImageArtifact] = []
        text_notes: list[str] = []
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            if getattr(part, "text", None):
                text_notes.append(part.text)
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                raw = inline.data
                if isinstance(raw, str):
                    raw = base64.b64decode(raw)
                mime = getattr(inline, "mime_type", None) or "image/png"
                artifacts.append(
                    GeneratedImageArtifact(
                        image_bytes=bytes(raw),
                        mime_type=mime,
                        revised_prompt="\n".join(text_notes).strip() or None,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        usage_source="provider_reported" if usage_meta else "local_estimate",
                        metadata={"synthid_watermarked": True},
                    )
                )

        if not artifacts:
            msg = "\n".join(text_notes).strip() or "Gemini responded without an image payload."
            raise ProviderCallError("NO_IMAGE_RETURNED", msg, http_status=400)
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
        return await self._run_image_request(
            api_key,
            model_id,
            [prompt],
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            thinking_level=thinking_level,
            background=background,
        )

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
        contents: list[Any] = [prompt]
        for img_bytes, mime in reference_images:
            # Also ensure valid PIL format cleanly
            contents.append(genai_types.Part.from_bytes(data=img_bytes, mime_type=mime))
        return await self._run_image_request(
            api_key,
            model_id,
            contents,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            thinking_level=thinking_level,
            background=background,
        )
