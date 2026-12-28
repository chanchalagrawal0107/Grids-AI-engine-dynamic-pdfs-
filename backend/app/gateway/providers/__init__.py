"""Provider adapters by name. Adding a provider = one module implementing base.Provider + one line here."""
from .base import Provider
from .bedrock import BedrockProvider
from .ollama import OllamaProvider
from .openai import OpenAIProvider

ADAPTERS: dict[str, type] = {"ollama": OllamaProvider, "openai": OpenAIProvider, "bedrock": BedrockProvider}


def build_providers(names: list[str]) -> dict[str, Provider]:
    unknown = set(names) - ADAPTERS.keys()
    if unknown:
        raise ValueError(f"No adapter for provider(s): {sorted(unknown)}")
    return {n: ADAPTERS[n]() for n in names}
