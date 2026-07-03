"""LLM prompt templates and provider adapters."""

from .client import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    LLM_PROVIDER_PRESETS,
    OpenAICompatibleClient,
    chat_completions_url,
    provider_preset_lines,
)

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "LLM_PROVIDER_PRESETS",
    "OpenAICompatibleClient",
    "chat_completions_url",
    "provider_preset_lines",
]
