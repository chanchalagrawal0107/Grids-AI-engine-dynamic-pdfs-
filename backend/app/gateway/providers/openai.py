"""OpenAI Chat Completions over HTTP. Works with any OpenAI-compatible endpoint via OPENAI_BASE_URL."""
import os
import time

import httpx

from ..schemas import ErrorCategory as C, GatewayError
from .base import ProviderCall, ProviderHealth, ProviderReply, http_error, redact


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str | None = None, base_url: str | None = None, transport: httpx.BaseTransport | None = None):
        self._key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self._client = httpx.Client(base_url=self.base_url, transport=transport)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"}

    def configured(self) -> tuple[bool, str]:
        return (True, "API key set") if self._key else (False, "OPENAI_API_KEY not set")

    def health(self) -> ProviderHealth:
        ok, detail = self.configured()
        if not ok:
            return ProviderHealth(False, detail)
        t = time.monotonic()
        try:
            r = self._client.get("/models", headers=self._headers(), timeout=5)
        except Exception as e:
            return ProviderHealth(False, f"unreachable: {type(e).__name__}")
        if r.status_code != 200:
            return ProviderHealth(False, f"HTTP {r.status_code}")
        models = {m["id"] for m in r.json().get("data", [])}
        return ProviderHealth(True, "reachable", models, int((time.monotonic() - t) * 1000))

    def generate(self, call: ProviderCall, timeout: float) -> ProviderReply:
        if not self._key:
            raise GatewayError(C.provider_auth, "openai: OPENAI_API_KEY not set")
        body = {"model": call.model, "messages": [m.model_dump() for m in call.messages], "max_completion_tokens": call.max_tokens}
        if call.temperature is not None:
            body["temperature"] = call.temperature
        if call.json_mode:
            body["response_format"] = (
                {"type": "json_schema", "json_schema": {"name": "output", "schema": call.json_schema}}
                if call.json_schema
                else {"type": "json_object"}
            )

        try:
            r = self._client.post("/chat/completions", json=body, headers=self._headers(), timeout=timeout)
        except httpx.TimeoutException:
            raise GatewayError(C.timeout, f"openai: no response within {timeout:.0f}s")
        except httpx.TransportError as e:
            raise GatewayError(C.provider_unavailable, f"openai: cannot connect ({type(e).__name__})")
        if r.status_code != 200:
            raise http_error(r.status_code, r.text, "openai")
        try:
            d = r.json()
            choice = d["choices"][0]
            usage = d.get("usage") or {}
            return ProviderReply(choice["message"]["content"] or "", usage.get("prompt_tokens"), usage.get("completion_tokens"), choice.get("finish_reason"))
        except (ValueError, KeyError, IndexError, TypeError):
            raise GatewayError(C.provider_error, f"openai: unexpected response: {redact(r.text, 120)}")
