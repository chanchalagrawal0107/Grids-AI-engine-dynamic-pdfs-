"""The Gateway: the single entry point engines use for model calls.

Engines call `gateway.generate(request, policy, request_id, schema_model=...)` and never touch a provider SDK.
"""
import json
import logging
import time
from pathlib import Path
from threading import Lock

from pydantic import BaseModel, ValidationError

from ..db import connect
from . import usage
from .providers.base import Provider, ProviderCall, ProviderReply
from .registry import ModelSpec, Registry
from .router import LiveState, TenantPolicy, detect_language, route
from .schemas import FALLBACK_OK, RETRYABLE, Attempt, ErrorCategory as C, GatewayError, GenerateRequest, GenerateResponse, Language, Message, Task, Usage

log = logging.getLogger("grids.gateway")

DEFAULT_MAX_TOKENS = {Task.general: 1024, Task.reasoning: 4096, Task.structured: 2048}  # thinking tokens count against the limit
LANGUAGE_HINT = {"ar": "Respond in Modern Standard Arabic.", "en": "Respond in English."}
MISSING_MODEL_TTL_S = 300
CONFIGURED_TTL_S = 60


def _sum(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else a + b


def parse_json(text: str, schema: dict | None, schema_model: type[BaseModel] | None):
    s = text.strip()
    if s.startswith("```"):  # tolerate fenced output
        s = s.split("\n", 1)[1] if "\n" in s else ""
        s = s.rsplit("```", 1)[0]
    data = json.loads(s)
    if schema_model is not None:
        return schema_model.model_validate(data).model_dump(mode="json")
    # ponytail: HTTP callers get top-level `required` checking only; engines pass a Pydantic schema_model for full validation.
    required = (schema or {}).get("required") or []
    if required:
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        missing = [k for k in required if k not in data]
        if missing:
            raise ValueError(f"missing required keys: {missing}")
    return data


class Gateway:
    def __init__(self, registry: Registry, providers: dict[str, Provider], db_path: Path, sleep=time.sleep):
        self.registry, self.providers, self.db_path, self._sleep = registry, providers, db_path, sleep
        self._lock = Lock()
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._missing_until: dict[str, float] = {}
        self._configured: tuple[float, set[str]] = (0.0, set())

    # ------------------------------------------------------------------ live state

    def live_state(self) -> LiveState:
        now = time.monotonic()
        with self._lock:
            if now - self._configured[0] > CONFIGURED_TTL_S:
                self._configured = (now, {n for n, p in self.providers.items() if p.configured()[0]})
            return LiveState(
                configured=set(self._configured[1]),
                open_circuits={p for p, t in self._open_until.items() if t > now},
                unavailable_models={m for m, t in self._missing_until.items() if t > now},
            )

    def _note(self, spec: ModelSpec, error: GatewayError | None) -> None:
        now, cfg = time.monotonic(), self.registry.gateway
        with self._lock:
            if error is None:
                self._failures[spec.provider] = 0
            elif error.category in (C.timeout, C.provider_unavailable):
                self._failures[spec.provider] = self._failures.get(spec.provider, 0) + 1
                if self._failures[spec.provider] >= cfg.circuit_failures:
                    self._open_until[spec.provider] = now + cfg.circuit_open_s
                    self._failures[spec.provider] = 0
                    log.warning("circuit opened for provider %s for %ss", spec.provider, cfg.circuit_open_s)
            elif error.category == C.model_not_found:
                self._missing_until[spec.id] = now + MISSING_MODEL_TTL_S

    # ------------------------------------------------------------------ generation

    @staticmethod
    def _prepare(req: GenerateRequest, json_schema: dict | None) -> list[Message]:
        hints = []
        if req.language:  # explicit language = desired output language; detected language only steers routing
            hints.append(LANGUAGE_HINT[req.language])
        if req.wants_json:
            hint = "Return only one valid JSON value: no prose, no code fences. Keep JSON keys exactly as specified."
            if json_schema:
                hint += "\nJSON Schema:\n" + json.dumps(json_schema, ensure_ascii=False)
            hints.append(hint)
        messages = list(req.messages)
        if hints:
            extra = "\n\n".join(hints)
            if messages[0].role == "system":
                messages[0] = Message(role="system", content=f"{messages[0].content}\n\n{extra}")
            else:
                messages.insert(0, Message(role="system", content=extra))
        return messages

    @staticmethod
    def _provider_call(provider: Provider, call: ProviderCall, timeout: float) -> ProviderReply:
        try:
            return provider.generate(call, timeout)
        except GatewayError:
            raise
        except Exception as e:  # adapter bug or unexpected SDK error: classify instead of crashing the caller
            log.exception("unclassified error from provider %s", getattr(provider, "name", "?"))
            raise GatewayError(C.provider_error, f"{getattr(provider, 'name', 'provider')}: unexpected error ({type(e).__name__})")

    def _call(self, spec: ModelSpec, req: GenerateRequest, messages: list[Message], max_tokens: int, json_schema: dict | None, schema_model) -> tuple[ProviderReply, object]:
        provider = self.providers[spec.provider]
        timeout = self.registry.providers[spec.provider].timeout_for(req.task == Task.reasoning)
        call = ProviderCall(spec.model, messages, req.temperature, max_tokens, req.wants_json, json_schema, req.task == Task.reasoning, spec.options)
        reply = self._provider_call(provider, call, timeout)
        if not reply.text.strip():
            why = "output truncated at max_tokens" if reply.finish_reason in ("length", "max_tokens") else "empty response"
            raise GatewayError(C.invalid_output, f"{spec.provider}: {why}")
        if not req.wants_json:
            return reply, None
        try:
            return reply, parse_json(reply.text, json_schema, schema_model)
        except (ValueError, ValidationError) as first:
            # One bounded repair round on the same model.
            repair = messages + [
                Message(role="assistant", content=reply.text),
                Message(role="user", content=f"That was not valid JSON for the required schema ({str(first)[:200]}). Return only the corrected JSON."),
            ]
            fixed = self._provider_call(provider, ProviderCall(**{**call.__dict__, "messages": repair}), timeout)
            merged = ProviderReply(fixed.text, _sum(reply.input_tokens, fixed.input_tokens), _sum(reply.output_tokens, fixed.output_tokens), fixed.finish_reason)
            try:
                return merged, parse_json(fixed.text, json_schema, schema_model)
            except (ValueError, ValidationError) as second:
                raise GatewayError(C.invalid_output, f"{spec.provider}: output is not valid JSON for the schema ({str(second)[:120]})")

    def generate(self, req: GenerateRequest, policy: TenantPolicy, request_id: str, schema_model: type[BaseModel] | None = None) -> GenerateResponse:
        started = time.monotonic()
        if schema_model is not None:
            req = req.model_copy(update={"response_format": "json"})
        json_schema = schema_model.model_json_schema() if schema_model is not None else req.json_schema
        language: Language = req.language or detect_language(req.messages)
        max_tokens = req.max_tokens or DEFAULT_MAX_TOKENS[req.task]
        base = {"tenant_id": policy.tenant_id, "request_id": request_id, "task": req.task.value, "language": language}
        rows: list[dict] = []
        attempts: list[Attempt] = []

        try:
            candidates = route(req, self.registry, policy, self.live_state(), language, max_tokens)
        except GatewayError as e:
            self._record([{**base, "attempt": 0, "status": "error", "error_category": e.category.value, "duration_ms": 0}])
            raise

        messages = self._prepare(req, json_schema)
        cfg = self.registry.gateway
        last: GatewayError | None = None
        for spec in candidates:
            for retry in range(cfg.max_retries + 1):
                if retry:
                    self._sleep(cfg.retry_backoff_s * 2 ** (retry - 1))
                t = time.monotonic()
                try:
                    reply, data = self._call(spec, req, messages, max_tokens, json_schema, schema_model)
                except GatewayError as e:
                    ms = int((time.monotonic() - t) * 1000)
                    last = e
                    self._note(spec, e)
                    attempts.append(Attempt(provider=spec.provider, model=spec.id, status=e.category.value, duration_ms=ms))
                    rows.append({**base, "attempt": len(attempts), "provider": spec.provider, "model": spec.id, "status": "error", "error_category": e.category.value, "duration_ms": ms})
                    log.info("request=%s tenant=%s provider=%s model=%s status=%s ms=%s", request_id, policy.tenant_id, spec.provider, spec.id, e.category.value, ms)
                    if e.category in RETRYABLE and retry < cfg.max_retries:
                        continue
                    break
                ms = int((time.monotonic() - t) * 1000)
                self._note(spec, None)
                cost = spec.cost(reply.input_tokens, reply.output_tokens)
                attempts.append(Attempt(provider=spec.provider, model=spec.id, status="ok", duration_ms=ms))
                rows.append({**base, "attempt": len(attempts), "provider": spec.provider, "model": spec.id, "status": "ok", "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens, "duration_ms": ms, "cost_usd": cost})
                log.info("request=%s tenant=%s provider=%s model=%s status=ok ms=%s", request_id, policy.tenant_id, spec.provider, spec.id, ms)
                self._record(rows)
                return GenerateResponse(
                    request_id=request_id, task=req.task, language=language, provider=spec.provider, model=spec.id, provider_model=spec.model,
                    content=reply.text, data=data, finish_reason=reply.finish_reason,
                    usage=Usage(input_tokens=reply.input_tokens, output_tokens=reply.output_tokens), cost_usd=cost,
                    duration_ms=int((time.monotonic() - started) * 1000), fallback_used=spec.id != candidates[0].id, attempts=attempts,
                )
            if last.category not in FALLBACK_OK:
                break

        self._record(rows)
        msg = last.message if len(attempts) == 1 else f"All {len(attempts)} attempts failed; last error: {last.message}"
        raise GatewayError(last.category, msg, attempts)

    def _record(self, rows: list[dict]) -> None:
        try:
            conn = connect(self.db_path)
            try:
                usage.record(conn, rows)
            finally:
                conn.close()
        except Exception:  # metering failure must not fail the user's request, but must be visible
            log.exception("failed to record usage for request %s", rows[0]["request_id"] if rows else "?")

    # ------------------------------------------------------------------ introspection

    def provider_status(self) -> list[dict]:
        live = self.live_state()
        out = []
        for name, spec in sorted(self.registry.providers.items(), key=lambda kv: kv[1].priority):
            configured, detail = self.providers[name].configured()
            out.append({"name": name, "priority": spec.priority, "timeout_s": spec.timeout_s, "reasoning_timeout_s": spec.timeout_for(True), "configured": configured, "detail": detail, "circuit": "open" if name in live.open_circuits else "closed"})
        return out

    def health(self) -> dict:
        now = time.monotonic()
        providers, healthy, configured = [], 0, 0
        for name in sorted(self.registry.providers, key=lambda n: self.registry.providers[n].priority):
            is_configured = self.providers[name].configured()[0]
            configured += is_configured
            h = self.providers[name].health()
            expected = [m for m in self.registry.models if m.provider == name and m.status == "available"]
            missing = [m.id for m in expected if h.models is not None and m.model not in h.models]
            with self._lock:
                for model_id in missing:  # don't route to models the provider says it doesn't have
                    self._missing_until[model_id] = now + MISSING_MODEL_TTL_S
            healthy += h.ok and is_configured
            providers.append({"name": name, "configured": is_configured, "ok": h.ok, "detail": h.detail, "latency_ms": h.latency_ms, "models_missing": missing})
        # Unconfigured providers are reported but don't degrade status: they are off by choice.
        status = "down" if not healthy else "ok" if healthy == configured else "degraded"
        return {"status": status, "providers": providers}
