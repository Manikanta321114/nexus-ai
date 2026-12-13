"""Hugging Face Inference Providers plugin using router.huggingface.co."""

from __future__ import annotations

import asyncio
import base64
import io
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
from huggingface_hub import AsyncInferenceClient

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
from app.providers.catalog import get_verified_huggingface_models, hf_dimensions_for
from app.security.sanitizer import redact_secrets


HF_WHOAMI_URL = "https://huggingface.co/api/whoami-v2"
_HF_WARM_CACHE: dict[str, Any] = {"ts": 0.0, "warm_ids": [], "details": {}}
_HF_CACHE_TTL_SECONDS = 600.0


class HuggingFaceProviderAdapter(BaseProviderAdapter):
    """Official Hugging Face Inference Providers adapter."""

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="huggingface",
            display_name="Hugging Face Inference Providers",
            billing_tier="credits_required",
            free_tier_summary="NO free tier exists on Inference Providers. Free HF accounts receive HTTP 402 Payment Required.",
            paid_only_summary="Requires a fine-grained token with 'Make calls to Inference Providers' permission plus PRO ($2/mo) or purchased credits.",
            key_prefix_hint="hf_...",
            revocation_url="https://huggingface.co/settings/tokens",
            docs_url="https://huggingface.co/docs/inference-providers",
            supports_custom_base_url=False,
            supports_live_model_discovery=True,
            supports_chat=True,
            supports_image_generation=True,
            supports_image_edit=True,
        )

    def catalog_models(self) -> list[ModelDescriptor]:
        return get_verified_huggingface_models()

    def check_key_format(self, api_key: str) -> tuple[bool, str]:
        cleaned = api_key.strip()
        if len(cleaned) < 16 or any(c.isspace() for c in cleaned):
            return False, "Hugging Face tokens must be at least 16 characters with no whitespace."
        if not cleaned.startswith("hf_"):
            return False, "Hugging Face User Access Tokens must start with 'hf_'."
        return True, "Format looks valid; verifying token permissions live with Hugging Face API."

    async def validate_key(self, api_key: str, base_url: str | None = None) -> KeyValidationResult:
        ok, msg = self.check_key_format(api_key)
        if not ok:
            return KeyValidationResult(status="invalid", detail=msg)

        headers = {"Authorization": f"Bearer {api_key.strip()}"}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(HF_WHOAMI_URL, headers=headers)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            return KeyValidationResult(
                status="provider_unavailable",
                detail=f"Network error contacting Hugging Face Hub: {redact_secrets(str(exc))}",
            )

        if resp.status_code == 401:
            return KeyValidationResult(
                status="invalid",
                detail="Hugging Face access token is invalid or revoked.",
            )
        if resp.status_code == 403:
            return KeyValidationResult(
                status="permission_denied",
                detail="Hugging Face rejected this token (403 Forbidden).",
            )
        if resp.status_code != 200:
            return KeyValidationResult(
                status="provider_unavailable",
                detail=f"Hugging Face whoami check returned HTTP {resp.status_code}.",
            )

        data = resp.json()
        username = data.get("name") or data.get("id") or "unknown"
        account_group = f"hf_user:{username}"
        auth_info = data.get("auth") or {}
        token_info = auth_info.get("accessToken") or {}
        role = token_info.get("role", "")

        # Verify fine-grained token scope includes inference.serverless.write
        if role == "fineGrained":
            fg = token_info.get("fineGrained") or {}
            global_scopes = fg.get("global") or []
            scoped_items = fg.get("scoped") or []
            has_inf = "inference.serverless.write" in global_scopes or any(
                "inference.serverless.write" in (item.get("permissions") or [])
                for item in scoped_items
            )
            if not has_inf:
                return KeyValidationResult(
                    status="permission_denied",
                    detail="Token authenticated as fine-grained token, but lacks 'Make calls to Inference Providers' permission.",
                    account_group=account_group,
                )

        # Fetch warm model IDs concurrently across catalog + trending tags (with cached safe fallback)
        warm_ids: set[str] = set()
        model_details: dict[str, dict[str, Any]] = {}
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
                catalog_ids = [m.id for m in self.catalog_models()]

                async def _probe_model(mid: str) -> None:
                    r = await client.get(
                        f"https://huggingface.co/api/models/{mid}",
                        params={"expand[]": ["inference", "pipeline_tag", "gated"]},
                    )
                    if r.status_code == 200:
                        d = r.json()
                        if d.get("inference") == "warm":
                            warm_ids.add(mid)
                        model_details[mid] = {
                            "inference": d.get("inference"),
                            "pipeline_tag": d.get("pipeline_tag"),
                            "gated": d.get("gated"),
                        }

                async def _probe_tag(tag: str) -> None:
                    r = await client.get(
                        "https://huggingface.co/api/models",
                        params={"inference": "warm", "pipeline_tag": tag, "sort": "trendingScore", "direction": "-1", "limit": "10"},
                    )
                    if r.status_code == 200:
                        for item in r.json():
                            if item.get("id"):
                                warm_ids.add(str(item["id"]))

                await asyncio.gather(
                    *(_probe_model(mid) for mid in catalog_ids),
                    *(_probe_tag(tag) for tag in ("text-generation", "image-text-to-text", "text-to-image", "image-to-image")),
                    return_exceptions=True,
                )
            if warm_ids:
                _HF_WARM_CACHE["ts"] = time.monotonic()
                _HF_WARM_CACHE["warm_ids"] = sorted(warm_ids)
                _HF_WARM_CACHE["details"] = model_details
        except Exception:
            pass

        if not warm_ids and (time.monotonic() - float(_HF_WARM_CACHE["ts"])) < _HF_CACHE_TTL_SECONDS:
            warm_ids = set(_HF_WARM_CACHE["warm_ids"])
            model_details = dict(_HF_WARM_CACHE["details"])

        return KeyValidationResult(
            status="valid",
            detail=f"Token verified for Hugging Face account '{username}'. Verified {len(warm_ids)} warm Inference Provider models (credits or PRO required).",
            accessible_models=sorted(warm_ids),
            account_group=account_group,
            official_quota_info={
                "official_quota_exposed": False,
                "account": username,
                "model_details": model_details,
                "note": "Check exact credit balance at huggingface.co/settings/billing. Unfunded free accounts receive 402 Payment Required on inference calls.",
            },
        )

    def _map_exception(self, exc: Exception, *, after_image_dispatch: bool = False) -> ProviderCallError:
        if isinstance(exc, ProviderCallError):
            return exc
        msg = redact_secrets(str(exc))[:300]
        lower = msg.lower()
        status_code = getattr(getattr(exc, "response", None), "status_code", None)

        if status_code == 401 or "401" in msg or "unauthorized" in lower:
            return ProviderCallError(
                "AUTH_INVALID",
                "Hugging Face token is invalid or revoked.",
                http_status=401,
                failover_eligible=True,
                key_status_update="invalid",
            )
        if status_code == 402 or "402" in msg or "payment required" in lower or "credit" in lower:
            return ProviderCallError(
                "QUOTA_EXHAUSTED",
                "Hugging Face Inference Providers credit limit reached (HTTP 402). Add credits or PRO subscription in HF Billing.",
                http_status=402,
                failover_eligible=True,
                key_status_update="quota_exhausted",
                account_level_exhaustion=True,
            )
        if status_code == 403 or "403" in msg or "gated" in lower or "permission" in lower:
            return ProviderCallError(
                "PERMISSION_DENIED",
                "Hugging Face denied access (check Inference Providers permission or accept gated model license on HF Hub).",
                http_status=403,
                failover_eligible=True,
                key_status_update="permission_denied",
            )
        if status_code == 429 or "429" in msg or "rate limit" in lower:
            return ProviderCallError(
                "RATE_LIMITED",
                "Hugging Face provider rate limit hit. Cooling down.",
                http_status=429,
                retryable=True,
                failover_eligible=True,
                retry_after_seconds=15,
                key_status_update="rate_limited",
            )
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
            if after_image_dispatch:
                return ProviderCallError(
                    "GENERATION_TIMEOUT_UNCERTAIN",
                    "Image generation timed out waiting for HF partner provider. Auto-retry skipped to avoid duplicate charges.",
                    http_status=504,
                    retryable=False,
                    failover_eligible=False,
                    uncertain_after_dispatch=True,
                )
            return ProviderCallError("TIMEOUT", "Hugging Face request timed out.", http_status=504, retryable=True, failover_eligible=True)
        return ProviderCallError(
            "PROVIDER_ERROR",
            f"Hugging Face provider error: {msg}",
            http_status=502,
            retryable=not after_image_dispatch,
            failover_eligible=not after_image_dispatch,
            uncertain_after_dispatch=after_image_dispatch,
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
        client = AsyncInferenceClient(provider="auto", api_key=api_key.strip(), timeout=90.0)
        payload = self._build_messages(messages, system_prompt)
        try:
            resp = await client.chat_completion(
                model=model_id,
                messages=payload,
                temperature=temperature,
                max_tokens=2048,
            )
        except Exception as exc:
            raise self._map_exception(exc) from exc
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
        client = AsyncInferenceClient(provider="auto", api_key=api_key.strip(), timeout=90.0)
        payload = self._build_messages(messages, system_prompt)
        in_tok = 0
        out_tok = 0
        has_usage = False
        try:
            stream = await client.chat_completion(
                model=model_id,
                messages=payload,
                temperature=temperature,
                max_tokens=2048,
                stream=True,
            )
            async for chunk in stream:
                if cancel_event and cancel_event.is_set():
                    break
                if getattr(chunk, "choices", None):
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
            raise self._map_exception(exc) from exc
        finally:
            await client.close()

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
        client = AsyncInferenceClient(provider="auto", api_key=api_key.strip(), timeout=180.0)
        width, height = hf_dimensions_for(aspect_ratio, resolution)
        kwargs: dict[str, Any] = {
            "prompt": prompt,
            "model": model_id,
            "width": width,
            "height": height,
        }
        if negative_prompt:
            kwargs["negative_prompt"] = negative_prompt
        if quality == "draft":
            kwargs["num_inference_steps"] = 20
        elif quality == "high":
            kwargs["num_inference_steps"] = 45
        elif quality == "standard":
            kwargs["num_inference_steps"] = 30

        try:
            pil_img = await client.text_to_image(**kwargs)
        except Exception as exc:
            raise self._map_exception(exc, after_image_dispatch=True) from exc
        finally:
            await client.close()

        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        return [GeneratedImageArtifact(image_bytes=buf.getvalue(), mime_type="image/png")]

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
        client = AsyncInferenceClient(provider="auto", api_key=api_key.strip(), timeout=180.0)
        ref_bytes, _ = reference_images[0]
        kwargs: dict[str, Any] = {
            "image": ref_bytes,
            "prompt": prompt,
            "model": model_id,
        }
        if negative_prompt:
            kwargs["negative_prompt"] = negative_prompt
        if quality == "high":
            kwargs["num_inference_steps"] = 40
        elif quality == "standard":
            kwargs["num_inference_steps"] = 28

        try:
            pil_img = await client.image_to_image(**kwargs)
        except Exception as exc:
            raise self._map_exception(exc, after_image_dispatch=True) from exc
        finally:
            await client.close()

        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        return [GeneratedImageArtifact(image_bytes=buf.getvalue(), mime_type="image/png")]
