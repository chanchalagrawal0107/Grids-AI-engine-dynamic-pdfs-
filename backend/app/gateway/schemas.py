"""Gateway contracts: request/response schemas, capabilities and the error model."""
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class Capability(StrEnum):
    chat = "chat"
    reasoning = "reasoning"
    json = "json"
    embeddings = "embeddings"
    speech_generation = "speech_generation"  # TTS with word timings
    # Declared so the registry/router can describe them; no adapter implements them yet.
    rerank = "rerank"
    image_generation = "image_generation"
    audio_transcription = "audio_transcription"


IMPLEMENTED_CAPABILITIES = {Capability.chat, Capability.reasoning, Capability.json, Capability.embeddings, Capability.speech_generation}


class Task(StrEnum):
    general = "general"
    reasoning = "reasoning"
    structured = "structured"


Language = Literal["ar", "en"]


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class GenerateRequest(BaseModel):
    task: Task = Task.general
    messages: list[Message] = Field(min_length=1)
    language: Language | None = Field(None, description="Output language; detected from user messages when omitted (routing only).")
    temperature: float | None = Field(None, ge=0, le=2)
    max_tokens: int | None = Field(None, ge=1, le=32768)
    response_format: Literal["text", "json"] = "text"
    json_schema: dict[str, Any] | None = None
    model: str | None = Field(None, description="Registry model id override (tenant must be allowed to override).")
    provider: str | None = Field(None, description="Restrict routing to one provider (tenant must be allowed to override).")
    allow_fallback: bool | None = Field(None, description="Default: true, except false when an explicit model is requested.")
    stream: bool = Field(False, description="HTTP only: stream the answer as Server-Sent Events (text output only).")

    @model_validator(mode="after")
    def _check(self) -> "GenerateRequest":
        if not any(m.role == "user" for m in self.messages):
            raise ValueError("messages must contain at least one user message")
        if self.task == Task.structured or self.json_schema is not None:
            self.response_format = "json"
        return self

    @property
    def wants_json(self) -> bool:
        return self.response_format == "json"


class EmbedRequest(BaseModel):
    input: list[str] = Field(min_length=1, max_length=256)
    model: str | None = Field(None, description="Registry embedding model id (tenant must be allowed to override).")

    @model_validator(mode="after")
    def _check(self) -> "EmbedRequest":
        if any(not t.strip() or len(t) > 8000 for t in self.input):
            raise ValueError("each input must be 1-8000 characters")
        return self


class EmbedResponse(BaseModel):
    request_id: str
    provider: str
    model: str
    provider_model: str
    dims: int
    vectors: list[list[float]]
    input_tokens: int | None = None
    duration_ms: int


class Usage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None


class Attempt(BaseModel):
    provider: str
    model: str
    status: str  # "ok" or an ErrorCategory value
    duration_ms: int


class GenerateResponse(BaseModel):
    request_id: str
    task: Task
    language: Language
    provider: str
    model: str
    provider_model: str
    content: str
    data: Any | None = Field(None, description="Parsed JSON when response_format=json.")
    finish_reason: str | None = None
    usage: Usage
    cost_usd: float | None = Field(None, description="Null when token counts or pricing are unavailable.")
    duration_ms: int
    fallback_used: bool
    attempts: list[Attempt]


class ErrorCategory(StrEnum):
    invalid_request = "invalid_request"
    budget_exceeded = "budget_exceeded"
    forbidden = "forbidden"
    model_not_found = "model_not_found"
    unsupported_capability = "unsupported_capability"
    timeout = "timeout"
    rate_limited = "rate_limited"
    provider_unavailable = "provider_unavailable"
    provider_auth = "provider_auth"
    invalid_output = "invalid_output"
    provider_error = "provider_error"
    internal = "internal"


HTTP_STATUS = {
    ErrorCategory.invalid_request: 400,
    ErrorCategory.forbidden: 403,
    ErrorCategory.budget_exceeded: 402,
    ErrorCategory.model_not_found: 404,
    ErrorCategory.unsupported_capability: 422,
    ErrorCategory.rate_limited: 429,
    ErrorCategory.timeout: 504,
    ErrorCategory.provider_unavailable: 503,
    ErrorCategory.provider_auth: 502,
    ErrorCategory.invalid_output: 502,
    ErrorCategory.provider_error: 502,
    ErrorCategory.internal: 500,
}

# Same model may succeed on a second try. Timeouts are excluded: re-sending a generation that just ran
# out of time usually times out again (measured: local reasoning), so they fall back to another model instead.
RETRYABLE = {ErrorCategory.rate_limited, ErrorCategory.provider_unavailable}
# Another model that meets the same requirements may succeed.
FALLBACK_OK = RETRYABLE | {ErrorCategory.timeout, ErrorCategory.provider_auth, ErrorCategory.model_not_found, ErrorCategory.invalid_output, ErrorCategory.provider_error}


class GatewayError(Exception):
    def __init__(self, category: ErrorCategory, message: str, attempts: list[Attempt] | None = None):
        super().__init__(message)
        self.category, self.message, self.attempts = category, message, attempts or []

    @property
    def status(self) -> int:
        return HTTP_STATUS[self.category]
