"""Pure routing: request + registry + tenant policy + live state -> ordered candidate models.

Every candidate satisfies the same task capabilities and language, so falling back never
silently drops a requirement. An explicit model override does not fall back unless asked to.
"""
import re
from dataclasses import dataclass, field

from .registry import ModelSpec, Registry
from .schemas import Capability, ErrorCategory as C, GatewayError, GenerateRequest, Language, Message, Task

_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LATIN = re.compile(r"[A-Za-z]")


@dataclass
class TenantPolicy:
    tenant_id: str
    allow_override: bool = False
    providers: set[str] | None = None  # None = every provider
    budget_usd: float | None = None  # monthly hard cap on priced spend
    token_quota: int | None = None  # monthly hard cap on input + output tokens


@dataclass
class LiveState:
    configured: set[str] = field(default_factory=set)  # providers with credentials/endpoint
    open_circuits: set[str] = field(default_factory=set)
    unavailable_models: set[str] = field(default_factory=set)  # recently reported missing by the provider


def detect_language(messages: list[Message]) -> Language:
    text = " ".join(m.content for m in messages if m.role == "user")
    return "ar" if len(_ARABIC.findall(text)) > len(_LATIN.findall(text)) else "en"


def required_capabilities(req: GenerateRequest) -> set[Capability]:
    caps = {Capability.chat}
    if req.task == Task.reasoning:
        caps.add(Capability.reasoning)
    if req.wants_json:
        caps.add(Capability.json)
    return caps


def estimate_tokens(req: GenerateRequest, max_tokens: int) -> int:
    # ponytail: ~2.5 chars/token covers Arabic (denser than English); swap for a tokenizer if limits get tight.
    return int(sum(len(m.content) for m in req.messages) / 2.5) + max_tokens


def route(req: GenerateRequest, registry: Registry, policy: TenantPolicy, live: LiveState, language: Language, max_tokens: int) -> list[ModelSpec]:
    if (req.model or req.provider) and not policy.allow_override:
        raise GatewayError(C.forbidden, "This tenant is not allowed to override the model or provider")
    if req.provider and req.provider not in registry.providers:
        raise GatewayError(C.model_not_found, f"Unknown provider '{req.provider}'")

    allowed = lambda p: policy.providers is None or p in policy.providers  # noqa: E731
    need = required_capabilities(req)
    tokens = estimate_tokens(req, max_tokens)

    def fits(m: ModelSpec) -> bool:
        return need <= m.capabilities and language in m.languages and (m.context_tokens is None or tokens <= m.context_tokens)

    def usable(m: ModelSpec) -> bool:
        return m.provider in live.configured and m.provider not in live.open_circuits and m.id not in live.unavailable_models

    explicit = None
    if req.model:
        explicit = registry.get(req.model)
        if explicit is None:
            raise GatewayError(C.model_not_found, f"Unknown model '{req.model}'")
        if req.provider and explicit.provider != req.provider:
            raise GatewayError(C.invalid_request, f"Model '{req.model}' does not belong to provider '{req.provider}'")
        if not allowed(explicit.provider):
            raise GatewayError(C.forbidden, f"This tenant may not use provider '{explicit.provider}'")
        if explicit.status != "available":
            raise GatewayError(C.model_not_found, f"Model '{req.model}' is disabled")
        if not fits(explicit):
            missing = sorted(need - explicit.capabilities) or ([language] if language not in explicit.languages else ["context window"])
            raise GatewayError(C.unsupported_capability, f"Model '{req.model}' does not support: {', '.join(missing)}")
        if not usable(explicit):
            raise GatewayError(C.provider_unavailable, f"Provider '{explicit.provider}' is not configured or temporarily unavailable")
    if req.provider and not allowed(req.provider):
        raise GatewayError(C.forbidden, f"This tenant may not use provider '{req.provider}'")

    order = {m.id: i for i, m in enumerate(registry.models)}
    compatible = sorted(
        (m for m in registry.models if m.status == "available" and allowed(m.provider) and fits(m) and (not req.provider or m.provider == req.provider)),
        key=lambda m: (registry.providers[m.provider].priority, language not in m.preferred_languages, not m.default, order[m.id]),
    )
    candidates = [m for m in compatible if usable(m)]

    fallback = req.allow_fallback if req.allow_fallback is not None else explicit is None
    if explicit:
        candidates = [explicit] + ([m for m in candidates if m.id != explicit.id] if fallback else [])
    if not candidates:
        if not compatible:
            caps = ", ".join(sorted(need))
            raise GatewayError(C.unsupported_capability, f"No enabled model supports [{caps}] in language '{language}' for this input size")
        raise GatewayError(C.provider_unavailable, "Compatible models exist but none of their providers is configured or currently available")
    return candidates[: 1 + registry.gateway.max_fallbacks] if fallback else candidates[:1]
