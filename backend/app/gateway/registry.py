"""Model registry loaded from backend/models.toml (path overridable with GATEWAY_REGISTRY)."""
import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from .schemas import Capability, Language

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "models.toml"


class GatewaySettings(BaseModel):
    max_retries: int = Field(1, ge=0, le=3)
    max_fallbacks: int = Field(2, ge=0, le=5)
    retry_backoff_s: float = Field(0.5, ge=0)
    circuit_failures: int = Field(3, ge=1)
    circuit_open_s: float = Field(30, ge=0)


class ProviderSpec(BaseModel):
    priority: int = 100
    timeout_s: float = Field(60, gt=0)
    reasoning_timeout_s: float | None = Field(None, gt=0, description="Defaults to timeout_s; thinking models need far longer.")

    def timeout_for(self, reasoning: bool) -> float:
        return self.reasoning_timeout_s if reasoning and self.reasoning_timeout_s else self.timeout_s


class ModelSpec(BaseModel):
    id: str
    provider: str
    model: str
    capabilities: set[Capability]
    languages: set[Language]
    preferred_languages: set[Language] = set()
    context_tokens: int | None = None
    status: Literal["available", "disabled"] = "available"
    default: bool = False
    options: dict[str, Any] = {}
    price_input_per_mtok: float | None = None
    price_output_per_mtok: float | None = None
    price_per_mchar: float | None = None  # speech models are priced per million characters
    price_effective: str | None = None
    notes: str = ""

    def cost(self, input_tokens: int | None, output_tokens: int | None) -> float | None:
        """Estimated USD cost, or None if token counts or pricing are missing (never guessed)."""
        if None in (input_tokens, output_tokens, self.price_input_per_mtok, self.price_output_per_mtok):
            return None
        return round((input_tokens * self.price_input_per_mtok + output_tokens * self.price_output_per_mtok) / 1_000_000, 8)

    def char_cost(self, characters: int) -> float | None:
        return None if self.price_per_mchar is None else round(characters * self.price_per_mchar / 1_000_000, 8)


class Registry(BaseModel):
    gateway: GatewaySettings = GatewaySettings()
    providers: dict[str, ProviderSpec]
    models: list[ModelSpec]

    @model_validator(mode="after")
    def _check(self) -> "Registry":
        ids = [m.id for m in self.models]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate model ids in registry")
        for m in self.models:
            if m.provider not in self.providers:
                raise ValueError(f"model {m.id} uses undeclared provider {m.provider}")
        return self

    @classmethod
    def load(cls, path: Path | None = None) -> "Registry":
        path = path or Path(os.environ.get("GATEWAY_REGISTRY") or DEFAULT_PATH)
        return cls.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))

    def get(self, model_id: str) -> ModelSpec | None:
        return next((m for m in self.models if m.id == model_id), None)
