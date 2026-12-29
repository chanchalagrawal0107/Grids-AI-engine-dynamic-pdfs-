"""The contract every provider adapter implements. Adapters know nothing about tenants, routing or usage."""
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ..schemas import ErrorCategory as C, GatewayError, Message


@dataclass
class ProviderCall:
    model: str  # provider-native model id
    messages: list[Message]
    temperature: float | None
    max_tokens: int
    json_mode: bool = False
    json_schema: dict[str, Any] | None = None
    reasoning: bool = False
    options: dict[str, Any] = field(default_factory=dict)  # per-model registry options


@dataclass
class ProviderReply:
    text: str
    input_tokens: int | None = None  # None = provider did not report it
    output_tokens: int | None = None
    finish_reason: str | None = None


@dataclass
class SpeechReply:
    audio: bytes
    format: str  # "wav" | "mp3"
    duration_ms: int | None  # None = unknown; the caller probes the file
    marks: list[dict]  # one per spoken word: {start_ms, end_ms (None = until the audio ends), char_start, char_end} in the input text
    marks_estimated: bool = False  # True when timings are spread by word length instead of measured


@dataclass
class ProviderHealth:
    ok: bool
    detail: str
    models: set[str] | None = None  # models the provider reports as present; None = not discoverable
    latency_ms: int | None = None


@runtime_checkable
class Provider(Protocol):
    name: str

    def configured(self) -> tuple[bool, str]:
        """Cheap, offline check: credentials/endpoint present. Never makes a network call."""

    def health(self) -> ProviderHealth:
        """Live check; may make one short network call."""

    def generate(self, call: ProviderCall, timeout: float) -> ProviderReply:
        """Raise GatewayError (classified) on any failure."""


_SECRET = re.compile(r"(sk-[A-Za-z0-9_\-]{6,}|AKIA[0-9A-Z]{12,}|gk_[A-Za-z0-9_\-]{6,}|Bearer\s+\S+)")


def redact(text: str, limit: int = 300) -> str:
    """Mask anything that looks like a credential and cap length before it reaches errors or logs."""
    return _SECRET.sub("[redacted]", text)[:limit]


def http_error(status: int, body: str, provider: str) -> GatewayError:
    """Map an HTTP error response to a classified GatewayError."""
    if status in (401, 403):
        return GatewayError(C.provider_auth, f"{provider}: authentication failed (HTTP {status})")  # never echo auth bodies
    category = {404: C.model_not_found, 408: C.timeout, 429: C.rate_limited}.get(status)
    if category is None:
        category = C.provider_unavailable if status >= 500 else C.invalid_request if status in (400, 413, 422) else C.provider_error
    return GatewayError(category, f"{provider}: HTTP {status}: {redact(body, 200)}")
