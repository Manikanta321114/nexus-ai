"""Intelligent intent routing across normal chat, coding, image generation, and image editing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.providers.registry import provider_registry


IntentType = Literal["normal_chat", "coding", "image_generation", "image_editing"]
ModeOverride = Literal["auto", "chat", "code", "image_generate", "image_edit"]

IMAGE_GEN_PATTERN = re.compile(
    r"\b(?:generate|create|draw|render|paint|make|design)\b.{0,40}\b(?:image|picture|photo|portrait|poster|illustration|artwork|logo|wallpaper|scene|character|concept art)\b",
    re.IGNORECASE,
)
IMAGE_EDIT_PATTERN = re.compile(
    r"\b(?:edit|modify|change|replace|remove|transform|turn\s+(?:this|my|it)|convert\s+(?:this|my)|inpaint|background|retouch|use\s+(?:this|my)\s+(?:photo|image|face))\b",
    re.IGNORECASE,
)
CODING_PATTERN = re.compile(
    r"(```|\b(?:python|typescript|javascript|react|fastapi|sql|dockerfile|regex|refactor|debug|stack trace|exception|traceback|function|class|async|endpoint|api|algorithm|compile)\b)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class RoutingDecision:
    intent: IntentType
    provider: str
    model: str
    requires_paid_confirmation: bool
    system_prompt: str | None
    reason: str


def classify_and_route(
    prompt: str,
    *,
    mode: ModeOverride = "auto",
    has_attached_image: bool = False,
    selected_chat_provider: str = "gemini",
    selected_chat_model: str = "gemini-4-hydrogen",
    default_image_provider: str = "gemini",
    default_image_model: str = "gemini-nano-banana-3",
    smart_routing: bool = True,
) -> RoutingDecision:
    """Classify request intent and resolve provider/model WITHOUT escalating to paid image models silently."""
    text = (prompt or "").strip()

    # 1. Explicit user mode always wins
    if mode == "image_edit":
        if not has_attached_image:
            return RoutingDecision(
                intent="image_editing",
                provider=default_image_provider,
                model=default_image_model,
                requires_paid_confirmation=True,
                system_prompt=None,
                reason="Explicit Image Editing mode selected.",
            )
        img_model = provider_registry.find_model(default_image_provider, default_image_model)
        is_paid = img_model.billing_tier != "free_tier_available" if img_model else True
        return RoutingDecision(
            intent="image_editing",
            provider=default_image_provider,
            model=default_image_model,
            requires_paid_confirmation=is_paid,
            system_prompt=None,
            reason=f"Explicit Image Editing routed to {default_image_provider}/{default_image_model}.",
        )

    if mode == "image_generate":
        img_model = provider_registry.find_model(default_image_provider, default_image_model)
        is_paid = img_model.billing_tier != "free_tier_available" if img_model else True
        return RoutingDecision(
            intent="image_generation",
            provider=default_image_provider,
            model=default_image_model,
            requires_paid_confirmation=is_paid,
            system_prompt=None,
            reason=f"Explicit Image Generation routed to {default_image_provider}/{default_image_model}.",
        )

    if mode == "code":
        return RoutingDecision(
            intent="coding",
            provider=selected_chat_provider,
            model=selected_chat_model,
            requires_paid_confirmation=False,
            system_prompt=(
                "You are NEXUS AI in Coding Assistant mode. Provide accurate, secure, production-ready "
                "code with clear explanations and fenced syntax-highlighted code blocks."
            ),
            reason="Explicit Coding mode using selected chat model.",
        )

    if mode == "chat" or not smart_routing:
        return RoutingDecision(
            intent="normal_chat",
            provider=selected_chat_provider,
            model=selected_chat_model,
            requires_paid_confirmation=False,
            system_prompt=None,
            reason="Standard chat mode.",
        )

    # 2. Smart auto classification
    if has_attached_image and IMAGE_EDIT_PATTERN.search(text):
        img_model = provider_registry.find_model(default_image_provider, default_image_model)
        is_paid = img_model.billing_tier != "free_tier_available" if img_model else True
        return RoutingDecision(
            intent="image_editing",
            provider=default_image_provider,
            model=default_image_model,
            requires_paid_confirmation=is_paid,
            system_prompt=None,
            reason=(
                "Detected image editing instruction with attached reference photo. "
                "Note: image editing models require paid API billing/credits."
            ),
        )

    if IMAGE_GEN_PATTERN.search(text):
        img_model = provider_registry.find_model(default_image_provider, default_image_model)
        is_paid = img_model.billing_tier != "free_tier_available" if img_model else True
        return RoutingDecision(
            intent="image_generation",
            provider=default_image_provider,
            model=default_image_model,
            requires_paid_confirmation=is_paid,
            system_prompt=None,
            reason=(
                "Detected image generation prompt. Routed to image model "
                f"{default_image_provider}/{default_image_model}."
            ),
        )

    if CODING_PATTERN.search(text):
        return RoutingDecision(
            intent="coding",
            provider=selected_chat_provider,
            model=selected_chat_model,
            requires_paid_confirmation=False,
            system_prompt=(
                "You are NEXUS AI in Software Engineering mode. Deliver precise, clean, well-typed code "
                "with concise reasoning."
            ),
            reason="Detected technical/coding query.",
        )

    return RoutingDecision(
        intent="normal_chat",
        provider=selected_chat_provider,
        model=selected_chat_model,
        requires_paid_confirmation=False,
        system_prompt=None,
        reason="General conversational query.",
    )
