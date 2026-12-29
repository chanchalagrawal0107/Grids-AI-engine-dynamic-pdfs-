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
from .providers.base import Provider, ProviderCall, ProviderReply, SpeechReply
from .registry import ModelSpec, Registry
from .router import LiveState, TenantPolicy, detect_language, route
from .schemas import (FALLBACK_OK, RETRYABLE, Attempt, Capability, EmbedRequest, EmbedResponse, ErrorCategory as C, GatewayError, GenerateRequest,
                      GenerateResponse, Language, Message, Task, Usage)

EMBED_BATCH = 32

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

    # ------------------------------------------------------------------ budgets

    def check_budget(self, policy: TenantPolicy) -> None:
        """Hard monthly caps (PDF-03/17): refuse before any model is called."""
        if policy.budget_usd is None and policy.token_quota is None:
            return
        conn = connect(self.db_path)
        try:
            usd, tokens = usage.month_spend(conn, policy.tenant_id)
        finally:
            conn.close()
        if policy.budget_usd is not None and usd >= policy.budget_usd:
            raise GatewayError(C.budget_exceeded, f"Monthly AI budget of ${policy.budget_usd:g} reached")
        if policy.token_quota is not None and tokens >= policy.token_quota:
            raise GatewayError(C.budget_exceeded, f"Monthly token quota of {policy.token_quota:,} reached")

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
            self.check_budget(policy)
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

    # ------------------------------------------------------------------ streaming

    def stream(self, req: GenerateRequest, policy: TenantPolicy, request_id: str):
        """Yields {"type": "delta", "text"} events, then {"type": "done", "response": GenerateResponse} or {"type": "error", ...}.

        Falls back to another model only before the first token: once text has reached the user, switching
        models mid-answer would silently change the answer, so a later failure ends the stream with an error.
        """
        if req.wants_json:
            raise GatewayError(C.invalid_request, "Streaming is available for text output only")
        started = time.monotonic()
        language: Language = req.language or detect_language(req.messages)
        max_tokens = req.max_tokens or DEFAULT_MAX_TOKENS[req.task]
        base = {"tenant_id": policy.tenant_id, "request_id": request_id, "task": req.task.value, "language": language}
        try:
            self.check_budget(policy)
            candidates = route(req, self.registry, policy, self.live_state(), language, max_tokens)
        except GatewayError as e:
            self._record([{**base, "attempt": 0, "status": "error", "error_category": e.category.value, "duration_ms": 0}])
            raise
        messages = self._prepare(req, None)
        rows, attempts, last = [], [], None
        for spec in candidates:
            provider = self.providers[spec.provider]
            call = ProviderCall(spec.model, messages, req.temperature, max_tokens, False, None, req.task == Task.reasoning, spec.options)
            timeout = self.registry.providers[spec.provider].timeout_for(req.task == Task.reasoning)
            t, sent = time.monotonic(), False
            try:
                if hasattr(provider, "stream"):
                    events = provider.stream(call, timeout)
                else:  # provider without streaming: deliver the whole answer as one delta
                    reply = self._provider_call(provider, call, timeout)
                    events = iter([("delta", reply.text), ("done", reply)])
                reply = None
                for kind, payload in events:
                    if kind == "delta":
                        sent = True
                        yield {"type": "delta", "text": payload}
                    else:
                        reply = payload
                if reply is None or not reply.text.strip():
                    raise GatewayError(C.invalid_output, f"{spec.provider}: empty response")
            except GatewayError as e:
                ms = int((time.monotonic() - t) * 1000)
                last = e
                self._note(spec, e)
                attempts.append(Attempt(provider=spec.provider, model=spec.id, status=e.category.value, duration_ms=ms))
                rows.append({**base, "attempt": len(attempts), "provider": spec.provider, "model": spec.id, "status": "error", "error_category": e.category.value, "duration_ms": ms})
                if sent or e.category not in FALLBACK_OK:
                    self._record(rows)
                    yield {"type": "error", "category": e.category.value, "message": e.message, "attempts": [a.model_dump() for a in attempts]}
                    return
                continue
            ms = int((time.monotonic() - t) * 1000)
            self._note(spec, None)
            cost = spec.cost(reply.input_tokens, reply.output_tokens)
            attempts.append(Attempt(provider=spec.provider, model=spec.id, status="ok", duration_ms=ms))
            rows.append({**base, "attempt": len(attempts), "provider": spec.provider, "model": spec.id, "status": "ok", "input_tokens": reply.input_tokens,
                         "output_tokens": reply.output_tokens, "duration_ms": ms, "cost_usd": cost})
            self._record(rows)
            yield {"type": "done", "response": GenerateResponse(
                request_id=request_id, task=req.task, language=language, provider=spec.provider, model=spec.id, provider_model=spec.model,
                content=reply.text, finish_reason=reply.finish_reason, usage=Usage(input_tokens=reply.input_tokens, output_tokens=reply.output_tokens),
                cost_usd=cost, duration_ms=int((time.monotonic() - started) * 1000), fallback_used=spec.id != candidates[0].id, attempts=attempts)}
            return
        self._record(rows)
        yield {"type": "error", "category": last.category.value, "message": f"All {len(attempts)} attempts failed; last error: {last.message}",
               "attempts": [a.model_dump() for a in attempts]}

    # ------------------------------------------------------------------ embeddings

    def embed(self, req: EmbedRequest, policy: TenantPolicy, request_id: str, pin: str | None = None) -> EmbedResponse:
        """Vectors for `req.input`. `pin` (engines only) fixes the model, because vectors from different models can't
        be compared: an index built with model X must be queried with model X, so a pinned call never falls back."""
        started = time.monotonic()
        base = {"tenant_id": policy.tenant_id, "request_id": request_id, "task": "embed", "language": None}
        allowed = lambda p: policy.providers is None or p in policy.providers  # noqa: E731
        wanted = pin or req.model
        try:
            self.check_budget(policy)
            if req.model and not policy.allow_override and not pin:
                raise GatewayError(C.forbidden, "This tenant is not allowed to override the model")
            if wanted:
                spec = self.registry.get(wanted)
                if spec is None or spec.status != "available":
                    raise GatewayError(C.model_not_found, f"Unknown or disabled model '{wanted}'")
                if Capability.embeddings not in spec.capabilities:
                    raise GatewayError(C.unsupported_capability, f"Model '{wanted}' does not produce embeddings")
                if not allowed(spec.provider):
                    raise GatewayError(C.forbidden, f"This tenant may not use provider '{spec.provider}'")
                candidates = [spec]
            else:
                candidates = self._capable(Capability.embeddings, policy)
                if not candidates:
                    raise GatewayError(C.unsupported_capability, "No configured model produces embeddings")
        except GatewayError as e:
            self._record([{**base, "attempt": 0, "status": "error", "error_category": e.category.value, "duration_ms": 0}])
            raise

        rows, attempts, last = [], [], None
        for spec in candidates:
            provider = self.providers[spec.provider]
            timeout = self.registry.providers[spec.provider].timeout_s
            t = time.monotonic()
            try:
                if not hasattr(provider, "embed"):
                    raise GatewayError(C.unsupported_capability, f"{spec.provider}: adapter has no embeddings")
                vectors, tokens = [], 0
                for i in range(0, len(req.input), EMBED_BATCH):
                    v, n = provider.embed(spec.model, req.input[i:i + EMBED_BATCH], timeout)
                    vectors += v
                    tokens = None if n is None or tokens is None else tokens + n
            except GatewayError as e:
                ms = int((time.monotonic() - t) * 1000)
                last = e
                self._note(spec, e)
                attempts.append(Attempt(provider=spec.provider, model=spec.id, status=e.category.value, duration_ms=ms))
                rows.append({**base, "attempt": len(attempts), "provider": spec.provider, "model": spec.id, "status": "error", "error_category": e.category.value, "duration_ms": ms})
                if e.category not in FALLBACK_OK:
                    break
                continue
            ms = int((time.monotonic() - t) * 1000)
            self._note(spec, None)
            rows.append({**base, "attempt": len(attempts) + 1, "provider": spec.provider, "model": spec.id, "status": "ok", "input_tokens": tokens,
                         "output_tokens": 0 if tokens is not None else None, "duration_ms": ms, "cost_usd": spec.cost(tokens, 0)})
            self._record(rows)
            return EmbedResponse(request_id=request_id, provider=spec.provider, model=spec.id, provider_model=spec.model, dims=len(vectors[0]),
                                 vectors=vectors, input_tokens=tokens, duration_ms=int((time.monotonic() - started) * 1000))
        self._record(rows)
        raise GatewayError(last.category, last.message if len(attempts) == 1 else f"All {len(attempts)} attempts failed; last error: {last.message}", attempts)

    def _capable(self, capability: Capability, policy: TenantPolicy, language: str | None = None) -> list[ModelSpec]:
        """Routable models with a capability (embeddings, speech), in fallback order."""
        live, order = self.live_state(), {m.id: i for i, m in enumerate(self.registry.models)}
        return sorted(
            (m for m in self.registry.models if m.status == "available" and capability in m.capabilities and (language is None or language in m.languages)
             and (policy.providers is None or m.provider in policy.providers)
             and m.provider in live.configured and m.provider not in live.open_circuits and m.id not in live.unavailable_models),
            key=lambda m: (self.registry.providers[m.provider].priority, not m.default, order[m.id]),
        )[: 1 + self.registry.gateway.max_fallbacks]

    # ------------------------------------------------------------------ speech

    def speech_candidates(self, language: str, policy: TenantPolicy) -> list[ModelSpec]:
        return self._capable(Capability.speech_generation, policy, language)

    def speak(self, text: str, language: str, voice: str, policy: TenantPolicy, request_id: str,
              candidates: list[ModelSpec] | None = None) -> tuple[SpeechReply, ModelSpec]:
        """Narration audio + word timings. `voice` is a role (hala | zaid); each model maps it to one of its voices."""
        base = {"tenant_id": policy.tenant_id, "request_id": request_id, "task": "tts", "language": language, "characters": len(text)}
        try:
            self.check_budget(policy)
        except GatewayError as e:
            self._record([{**base, "attempt": 0, "status": "error", "error_category": e.category.value, "duration_ms": 0}])
            raise
        candidates = self.speech_candidates(language, policy) if candidates is None else candidates
        if not candidates:
            self._record([{**base, "attempt": 0, "status": "error", "error_category": C.unsupported_capability.value, "duration_ms": 0}])
            raise GatewayError(C.unsupported_capability, f"No configured voice for language '{language}'")
        rows, attempts, last = [], [], None
        for spec in candidates:
            provider, t = self.providers[spec.provider], time.monotonic()
            try:
                if not hasattr(provider, "speak"):
                    raise GatewayError(C.unsupported_capability, f"{spec.provider}: adapter has no speech")
                reply = provider.speak(spec.model, text, language, voice, spec.options, self.registry.providers[spec.provider].timeout_s)
            except GatewayError as e:
                ms = int((time.monotonic() - t) * 1000)
                last = e
                self._note(spec, e)
                attempts.append(Attempt(provider=spec.provider, model=spec.id, status=e.category.value, duration_ms=ms))
                rows.append({**base, "attempt": len(attempts), "provider": spec.provider, "model": spec.id, "status": "error", "error_category": e.category.value, "duration_ms": ms})
                if e.category not in FALLBACK_OK and e.category != C.unsupported_capability:
                    break
                continue
            self._note(spec, None)
            rows.append({**base, "attempt": len(attempts) + 1, "provider": spec.provider, "model": spec.id, "status": "ok", "duration_ms": int((time.monotonic() - t) * 1000),
                         "media_seconds": reply.duration_ms / 1000 if reply.duration_ms else None, "cost_usd": spec.char_cost(len(text))})
            self._record(rows)
            return reply, spec
        self._record(rows)
        raise GatewayError(last.category, last.message if len(attempts) == 1 else f"All {len(attempts)} attempts failed; last error: {last.message}", attempts)

    def _record(self, rows: list[dict]) -> None:
        try:
            conn = connect(self.db_path)
            try:
                usage.record(conn, rows)
            finally:
                conn.close()
        except Exception:  # metering failure must not fail the user's request, but must be visible
            log.exception("failed to record usage for request %s", rows[0]["request_id"] if rows else "?")

    def warm_up(self) -> dict:
        """Load the default local chat and embedding models into memory before the first user waits for them.
        Calls the providers directly (no tenant, so nothing is metered); failures are reported, never raised."""
        done, live = {}, self.live_state()
        local = lambda cap: next((m for m in self.registry.models if m.default and m.status == "available" and cap in m.capabilities  # noqa: E731
                                  and m.provider == "ollama" and m.provider in live.configured), None)
        chat, emb = local(Capability.chat), local(Capability.embeddings)
        for spec, run in ((chat, lambda p, s: p.generate(ProviderCall(s.model, [Message(role="user", content="ok")], 0, 1, options=s.options), 600)),
                          (emb, lambda p, s: p.embed(s.model, ["warm up"], 120))):
            if spec is None:  # only local models have a load time to hide
                continue
            t = time.monotonic()
            try:
                run(self.providers[spec.provider], spec)
                done[spec.id] = round(time.monotonic() - t, 1)
            except Exception as e:
                done[spec.id] = f"failed: {type(e).__name__}"
        log.info("warm-up: %s", done)
        return done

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
