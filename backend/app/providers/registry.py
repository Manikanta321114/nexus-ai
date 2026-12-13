"""Modular provider plugin registry. Adding/removing adapters requires zero frontend changes."""

from __future__ import annotations

from app.providers.base import BaseProviderAdapter, ModelDescriptor, ProviderDescriptor
from app.providers.compat_adapter import CompatibleProviderAdapter
from app.providers.gemini_adapter import GeminiProviderAdapter
from app.providers.hf_adapter import HuggingFaceProviderAdapter
from app.providers.openai_adapter import OpenAIProviderAdapter


class ProviderRegistry:
    """Central registry of modular AI provider adapters."""

    def __init__(self) -> None:
        self._adapters: dict[str, BaseProviderAdapter] = {}
        self.register(GeminiProviderAdapter())
        self.register(OpenAIProviderAdapter())
        self.register(HuggingFaceProviderAdapter())
        self.register(CompatibleProviderAdapter())

    def register(self, adapter: BaseProviderAdapter) -> None:
        self._adapters[adapter.descriptor().id] = adapter

    def unregister(self, provider_id: str) -> None:
        self._adapters.pop(provider_id, None)

    def get(self, provider_id: str) -> BaseProviderAdapter:
        adapter = self._adapters.get(provider_id)
        if not adapter:
            raise KeyError(f"Unknown provider '{provider_id}'.")
        return adapter

    def has(self, provider_id: str) -> bool:
        return provider_id in self._adapters

    def list_descriptors(self) -> list[ProviderDescriptor]:
        return [adapter.descriptor() for adapter in self._adapters.values()]

    def list_catalog_models(self, provider_id: str | None = None) -> list[ModelDescriptor]:
        if provider_id:
            return self.get(provider_id).catalog_models()
        models: list[ModelDescriptor] = []
        for adapter in self._adapters.values():
            models.extend(adapter.catalog_models())
        return models

    def find_model(self, provider_id: str, model_id: str) -> ModelDescriptor | None:
        for m in self.get(provider_id).catalog_models():
            if m.id == model_id:
                return m
        return None


provider_registry = ProviderRegistry()
