"""Base contracts, capability schemas, and structured exceptions for provider adapters."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from typing import Any, Literal


BillingTier = Literal["free_tier_available", "paid_only", "credits_required", "custom"]
KeyStatus = Literal[
    "awaiting_validation",
    "valid",
    "invalid",
    "quota_exhausted",
    "rate_limited",
    "permission_denied",
    "provider_unavailable",
]


@dataclass(slots=True)
class ImageParameterSchema:
    """Declares exact image settings supported by a specific model so UI never renders unsupported controls."""

    supports_negative_prompt: bool = False
    aspect_ratios: list[str] = field(default_factory=list)
    resolutions: list[str] = field(default_factory=list)
    sizes: list[str] = field(default_factory=list)
    max_num_images: int = 1
    qualities: list[str] = field(default_factory=list)
    thinking_levels: list[str] = field(default_factory=list)
    backgrounds: list[str] = field(default_factory=list)
    supports_reference_images: bool = False
    max_reference_images: int = 0
    supports_image_edit: bool = False
    supports_style_prompting: bool = True
    supports_cancellation: bool = True
    pricing_note: str = ""
    estimated_usd_per_image: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ModelDescriptor:
    """Verified capability description for an individual AI model."""

    id: str
    provider: str
    display_name: str
    description: str
    billing_tier: BillingTier
    free_quota_note: str = ""
    paid_only_note: str = ""
    gated_status: str = "open"  # open | auto | manual
    supports_text_chat: bool = False
    supports_streaming: bool = False
    supports_vision_input: bool = False
    supports_image_generation: bool = False
    supports_image_edit: bool = False
    supports_reference_images: bool = False
    max_reference_images: int = 0
    parameter_schema: ImageParameterSchema | None = None
    context_window: int | None = None
    live_available: bool | None = None
    supported_methods: list[str] = field(default_factory=list)
    metadata_source: str = ""
    last_verified: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data


@dataclass(slots=True)
class ProviderDescriptor:
    """Plugin metadata rendered dynamically by the frontend without hardcoded provider branches."""

    id: str
    display_name: str
    billing_tier: BillingTier
    free_tier_summary: str
    paid_only_summary: str
    key_prefix_hint: str
    revocation_url: str
    docs_url: str
    supports_custom_base_url: bool = False
    supports_live_model_discovery: bool = True
    supports_chat: bool = True
    supports_image_generation: bool = False
    supports_image_edit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class KeyValidationResult:
    """Outcome of a live multi-step provider API key validation."""

    status: KeyStatus
    detail: str
    accessible_models: list[str] = field(default_factory=list)
    official_quota_info: dict[str, Any] = field(default_factory=dict)
    account_group: str | None = None


@dataclass(slots=True)
class ChatResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    usage_source: str = "provider_reported"  # provider_reported | local_estimate
    finish_reason: str = "stop"
    official_headers: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class StreamChunk:
    delta_text: str = ""
    done: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    usage_source: str = "local_estimate"


@dataclass(slots=True)
class GeneratedImageArtifact:
    image_bytes: bytes
    mime_type: str
    revised_prompt: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    usage_source: str = "local_estimate"
    metadata: dict[str, Any] = field(default_factory=dict)


class ProviderCallError(Exception):
    """Structured non-leaking exception mapped from provider HTTP/SDK failures."""

    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        http_status: int = 502,
        retryable: bool = False,
        failover_eligible: bool = False,
        retry_after_seconds: int | None = None,
        key_status_update: KeyStatus | None = None,
        account_level_exhaustion: bool = False,
        uncertain_after_dispatch: bool = False,
        official_quota_info: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.failover_eligible = failover_eligible
        self.retry_after_seconds = retry_after_seconds
        self.key_status_update = key_status_update
        self.account_level_exhaustion = account_level_exhaustion
        self.uncertain_after_dispatch = uncertain_after_dispatch
        self.official_quota_info = official_quota_info or {}


class BaseProviderAdapter(ABC):
    """Contract that every AI provider plugin implements."""

    @abstractmethod
    def descriptor(self) -> ProviderDescriptor:
        ...

    @abstractmethod
    def catalog_models(self) -> list[ModelDescriptor]:
        ...

    @abstractmethod
    def check_key_format(self, api_key: str) -> tuple[bool, str]:
        ...

    @abstractmethod
    async def validate_key(
        self, api_key: str, base_url: str | None = None
    ) -> KeyValidationResult:
        ...

    @abstractmethod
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
        ...

    @abstractmethod
    def chat_stream(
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
        ...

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
        raise ProviderCallError(
            "UNSUPPORTED_OPERATION",
            f"Provider '{self.descriptor().display_name}' does not support image generation for model '{model_id}'.",
            http_status=400,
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
        raise ProviderCallError(
            "UNSUPPORTED_OPERATION",
            f"Provider '{self.descriptor().display_name}' does not support image editing for model '{model_id}'.",
            http_status=400,
        )
