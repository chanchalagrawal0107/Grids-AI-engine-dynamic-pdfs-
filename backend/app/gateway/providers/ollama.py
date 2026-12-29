"""Ollama native API (/api/chat, /api/embed): token counts, JSON-schema output, thinking control, streaming, embeddings."""
import json
import os
import time

import httpx

from ..schemas import ErrorCategory as C, GatewayError
from .base import ProviderCall, ProviderHealth, ProviderReply, http_error, redact


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str | None = None, transport: httpx.BaseTransport | None = None):
        # 127.0.0.1 rather than localhost: avoids a measured ~2 s IPv6-first lookup penalty per request on Windows.
        self.base_url = (base_url or os.environ.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
        self._client = httpx.Client(base_url=self.base_url, transport=transport)
        # How long Ollama keeps a model in GPU memory after a request (its default, 5 min, made the first question after a pause
        # wait ~16 s for a reload: README §T.4). Set "-1" to keep models loaded for good.
        self.keep_alive = os.environ.get("OLLAMA_KEEP_ALIVE", "30m")

    def configured(self) -> tuple[bool, str]:
        return True, f"endpoint {self.base_url}"

    def health(self) -> ProviderHealth:
        t = time.monotonic()
        try:
            r = self._client.get("/api/tags", timeout=5)
            r.raise_for_status()
            models = {m["name"] for m in r.json().get("models", [])}
        except Exception as e:  # health must never raise
            return ProviderHealth(False, f"unreachable: {type(e).__name__}")
        return ProviderHealth(True, f"{len(models)} models installed", models, int((time.monotonic() - t) * 1000))

    def generate(self, call: ProviderCall, timeout: float) -> ProviderReply:
        options = {"num_predict": call.max_tokens}
        if call.temperature is not None:
            options["temperature"] = call.temperature
        if "num_ctx" in call.options:  # without it Ollama silently truncates long prompts to its default window
            options["num_ctx"] = call.options["num_ctx"]
        body = {"model": call.model, "messages": [m.model_dump() for m in call.messages], "stream": False, "options": options, "keep_alive": self.keep_alive}
        if call.json_mode:
            body["format"] = call.json_schema or "json"
        if call.options.get("think"):  # only models that support the think flag; others reject it
            body["think"] = call.reasoning

        try:
            r = self._client.post("/api/chat", json=body, timeout=timeout)
        except httpx.TimeoutException:
            raise GatewayError(C.timeout, f"ollama: no response within {timeout:.0f}s")
        except httpx.TransportError as e:
            raise GatewayError(C.provider_unavailable, f"ollama: cannot connect ({type(e).__name__})")
        if r.status_code != 200:
            raise http_error(r.status_code, r.text, "ollama")
        try:
            d = r.json()
            text = d["message"]["content"]
        except (ValueError, KeyError, TypeError):
            raise GatewayError(C.provider_error, f"ollama: unexpected response: {redact(r.text, 120)}")
        return ProviderReply(text, d.get("prompt_eval_count"), d.get("eval_count"), d.get("done_reason"))

    # ------------------------------------------------------------------ embeddings + streaming

    def embed(self, model: str, texts: list[str], timeout: float) -> tuple[list[list[float]], int | None]:
        try:
            r = self._client.post("/api/embed", json={"model": model, "input": texts, "truncate": True, "keep_alive": self.keep_alive}, timeout=timeout)
        except httpx.TimeoutException:
            raise GatewayError(C.timeout, f"ollama: no embeddings within {timeout:.0f}s")
        except httpx.TransportError as e:
            raise GatewayError(C.provider_unavailable, f"ollama: cannot connect ({type(e).__name__})")
        if r.status_code != 200:
            raise http_error(r.status_code, r.text, "ollama")
        d = r.json()
        vectors = d.get("embeddings") or []
        if len(vectors) != len(texts):
            raise GatewayError(C.provider_error, "ollama: embedding count does not match input count")
        return vectors, d.get("prompt_eval_count")

    def stream(self, call: ProviderCall, timeout: float):
        """Yields ("delta", text) ... then ("done", ProviderReply)."""
        options = {"num_predict": call.max_tokens}
        if call.temperature is not None:
            options["temperature"] = call.temperature
        if "num_ctx" in call.options:
            options["num_ctx"] = call.options["num_ctx"]
        body = {"model": call.model, "messages": [m.model_dump() for m in call.messages], "stream": True, "options": options, "keep_alive": self.keep_alive}
        if call.options.get("think"):
            body["think"] = call.reasoning
        text, last = [], {}
        try:
            with self._client.stream("POST", "/api/chat", json=body, timeout=timeout) as r:
                if r.status_code != 200:
                    raise http_error(r.status_code, r.read().decode("utf-8", "replace"), "ollama")
                for line in r.iter_lines():
                    if not line.strip():
                        continue
                    d = json.loads(line)
                    if d.get("error"):
                        raise GatewayError(C.provider_error, f"ollama: {redact(str(d['error']), 120)}")
                    piece = (d.get("message") or {}).get("content") or ""
                    if piece:
                        text.append(piece)
                        yield "delta", piece
                    if d.get("done"):
                        last = d
        except httpx.TimeoutException:
            raise GatewayError(C.timeout, f"ollama: stream stalled for {timeout:.0f}s")
        except httpx.TransportError as e:
            raise GatewayError(C.provider_unavailable, f"ollama: cannot connect ({type(e).__name__})")
        yield "done", ProviderReply("".join(text), last.get("prompt_eval_count"), last.get("eval_count"), last.get("done_reason"))
