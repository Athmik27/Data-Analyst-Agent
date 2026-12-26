from __future__ import annotations

from ..config import Settings
from ..errors import LLMError
from .base import LLMClient, LLMResponse, estimate_cost

__all__ = ["LLMClient", "LLMResponse", "estimate_cost", "get_client"]


def get_client(settings: Settings) -> LLMClient:
    if settings.provider == "mock":
        from .mock import MockClient

        return MockClient()
    if settings.provider == "anthropic":
        from .anthropic_client import AnthropicClient

        return AnthropicClient()
    if settings.provider == "ollama":
        from .ollama_client import OllamaClient

        return OllamaClient(settings.ollama_url)
    raise LLMError(f"Unknown provider {settings.provider!r} (use mock, anthropic or ollama)")
