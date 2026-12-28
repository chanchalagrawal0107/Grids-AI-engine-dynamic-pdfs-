"""Gateway service through the HTTP API, with scripted fake providers (no network, no credentials)."""
import pytest
from pydantic import BaseModel

from app.db import connect
from app.gateway.providers.base import ProviderReply
from app.gateway.router import TenantPolicy
from app.gateway.schemas import ErrorCategory as C, GatewayError, GenerateRequest

AR_Q = "اشرحي الخَلِيَّةَ للأطفال في جملة."
AR_A = "الخَلِيَّةُ هي أصغرُ وحدةٍ حيّةٍ، مثلُ لَبِنَةٍ صغيرةٍ في بناءِ جسمِك."


def gen(client, headers, text="hi", **kw):
    return client.post("/v1/ai/generate", json={"messages": [{"role": "user", "content": text}], **kw}, headers=headers)


def usage_rows(settings, tenant_id):
    conn = connect(settings.db_path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM usage_logs WHERE tenant_id = ? ORDER BY id", (tenant_id,))]
    conn.close()
    return rows


# ---------------------------------------------------------------- authentication

@pytest.mark.parametrize("method,path", [("get", "/v1/ai/providers"), ("get", "/v1/ai/models"), ("get", "/v1/ai/health"), ("post", "/v1/ai/generate"), ("get", "/v1/ai/usage")])
def test_all_gateway_endpoints_require_auth(ai_client, method, path):
    assert getattr(ai_client, method)(path).status_code == 401
    assert getattr(ai_client, method)(path, headers={"Authorization": "Bearer wrong"}).status_code == 401


# ---------------------------------------------------------------- English / Arabic

def test_english_generation(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [ProviderReply("Hello there!", 12, 4, "stop")]
    _, h = tenant("t")
    r = gen(ai_client, h, "Say hello", temperature=0.1, max_tokens=50)
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["content"], d["language"], d["provider"], d["model"], d["provider_model"]) == ("Hello there!", "en", "a", "a/main", "main")
    assert d["usage"] == {"input_tokens": 12, "output_tokens": 4} and d["fallback_used"] is False
    assert d["request_id"] == r.headers["x-request-id"]
    sent = fakes["a"].calls[0]
    assert sent.temperature == 0.1 and sent.max_tokens == 50


def test_arabic_preserved_and_detected(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [ProviderReply(AR_A, 20, 15, "stop")]
    _, h = tenant("t")
    r = gen(ai_client, h, AR_Q)
    assert r.status_code == 200
    assert r.json()["content"] == AR_A  # byte-identical, diacritics intact
    assert r.json()["language"] == "ar"
    assert fakes["a"].calls[0].messages[-1].content == AR_Q
    assert "\\u" not in r.text  # served as real UTF-8, not escaped


def test_explicit_language_adds_output_hint_detected_does_not(ai_client, tenant, fakes):
    _, h = tenant("t")
    gen(ai_client, h, "Describe a cell", language="ar")
    system = fakes["a"].calls[-1].messages[0]
    assert system.role == "system" and "Arabic" in system.content
    gen(ai_client, h, "Describe a cell")
    assert fakes["a"].calls[-1].messages[0].role == "user"


def test_arabic_request_never_routes_to_english_only_model(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [GatewayError(C.provider_error, "boom")]
    _, h = tenant("t")
    d = gen(ai_client, h, AR_Q).json()
    assert d["model"] == "b/backup"  # skipped a/small (en-only) even though it ranks above b/backup
    assert [a["model"] for a in d["attempts"]] == ["a/main", "b/backup"]


# ---------------------------------------------------------------- structured JSON

def test_json_output_parsed_with_arabic_values(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [ProviderReply('```json\n{"title": "المجاهر", "keywords": ["عدسة", "خلية"]}\n```', 30, 20, "stop")]
    _, h = tenant("t")
    schema = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title", "keywords"]}
    r = gen(ai_client, h, "lesson meta", task="structured", json_schema=schema)
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"title": "المجاهر", "keywords": ["عدسة", "خلية"]}
    call = fakes["a"].calls[0]
    assert call.json_mode and call.json_schema == schema
    assert "JSON" in call.messages[0].content


def test_invalid_json_gets_one_repair_round(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [ProviderReply("not json", 5, 5), ProviderReply('{"title": "ok", "keywords": []}', 6, 6)]
    _, h = tenant("t")
    r = gen(ai_client, h, "x", response_format="json", json_schema={"required": ["title", "keywords"]})
    assert r.status_code == 200 and r.json()["data"]["title"] == "ok"
    assert r.json()["usage"] == {"input_tokens": 11, "output_tokens": 11}  # both calls metered
    assert len(fakes["a"].calls) == 2 and fakes["a"].calls[1].messages[-2].content == "not json"


def test_json_still_invalid_after_repair_falls_back(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [ProviderReply("nope")]
    fakes["b"].script["backup"] = [ProviderReply('{"title": "b"}')]
    _, h = tenant("t")
    d = gen(ai_client, h, "x", response_format="json", json_schema={"required": ["title"]}, language="en").json()
    assert d["model"] == "b/backup" and d["fallback_used"] is True
    assert d["attempts"][0]["status"] == "invalid_output"


def test_engine_python_api_validates_with_pydantic_model(gw, tenant, fakes):
    class Lesson(BaseModel):
        title: str
        points: list[str]

    tid, _ = tenant("t")
    fakes["a"].script["main"] = [ProviderReply('{"title": "Cells"}'), ProviderReply('{"title": "Cells", "points": ["a", "b"]}')]
    res = gw.generate(GenerateRequest(messages=[{"role": "user", "content": "lesson"}]), TenantPolicy(tid), "req-1", schema_model=Lesson)
    assert res.data == {"title": "Cells", "points": ["a", "b"]}
    assert fakes["a"].calls[0].json_schema["required"] == ["title", "points"]


# ---------------------------------------------------------------- reliability

def test_timeout_falls_back_without_retrying_same_model(ai_client, tenant, fakes, settings):
    fakes["a"].script["main"] = [GatewayError(C.timeout, "slow")]
    fakes["a"].script["small"] = [GatewayError(C.timeout, "slow")]
    tid, h = tenant("t")
    d = gen(ai_client, h, "hi").json()
    assert d["model"] == "b/backup" and d["fallback_used"] is True
    assert [(a["model"], a["status"]) for a in d["attempts"]] == [("a/main", "timeout"), ("a/small", "timeout"), ("b/backup", "ok")]
    assert len(usage_rows(settings, tid)) == 3


def test_rate_limit_is_retried_on_same_model_then_succeeds(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [GatewayError(C.rate_limited, "slow down"), ProviderReply("ok", 1, 1)]
    _, h = tenant("t")
    d = gen(ai_client, h).json()
    assert d["model"] == "a/main" and d["fallback_used"] is False
    assert [a["status"] for a in d["attempts"]] == ["rate_limited", "ok"]


def test_reasoning_uses_reasoning_timeout(gw, tenant, fakes):
    seen = []
    fakes["a"].generate = lambda call, timeout: (seen.append(timeout), ProviderReply("42", 1, 1))[1]
    gw.registry.providers["a"].reasoning_timeout_s = 99
    tid, _ = tenant("t")
    gw.generate(GenerateRequest(messages=[{"role": "user", "content": "q"}], task="reasoning", max_tokens=10), TenantPolicy(tid), "r")
    gw.generate(GenerateRequest(messages=[{"role": "user", "content": "q"}]), TenantPolicy(tid), "r2")
    assert seen == [99, 5]


def test_all_attempts_fail_returns_classified_error(ai_client, tenant, fakes):
    for p, m in (("a", "main"), ("a", "small"), ("b", "backup")):
        fakes[p].script[m] = [GatewayError(C.provider_unavailable, f"{p} down")]
    _, h = tenant("t")
    r = gen(ai_client, h)
    assert r.status_code == 503
    e = r.json()["error"]
    assert e["category"] == "provider_unavailable" and e["request_id"] == r.headers["x-request-id"]
    assert len(e["attempts"]) == 6 and "All 6 attempts failed" in e["message"]  # 3 models x (1 + 1 retry)


def test_non_recoverable_error_stops_without_fallback(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [GatewayError(C.invalid_request, "context too long")]
    _, h = tenant("t")
    r = gen(ai_client, h)
    assert r.status_code == 400 and len(r.json()["error"]["attempts"]) == 1
    assert fakes["b"].calls == []


def test_max_tokens_truncation_is_reported_not_returned_empty(ai_client, tenant, fakes):
    fakes["a"].script["main"] = [ProviderReply("", 10, 100, "length")]
    _, h = tenant("t")
    d = gen(ai_client, h, "x", task="reasoning", max_tokens=100).json()  # only a/main can reason -> no fallback candidate
    assert d["error"]["category"] == "invalid_output" and "truncated" in d["error"]["message"]


def test_circuit_opens_after_repeated_availability_failures(gw, tenant, fakes):
    tid, _ = tenant("t")
    fakes["a"].script["main"] = [GatewayError(C.provider_unavailable, "down")]
    fakes["a"].script["small"] = [GatewayError(C.provider_unavailable, "down")]
    gw.generate(GenerateRequest(messages=[{"role": "user", "content": "hi"}]), TenantPolicy(tid), "r1")
    assert "a" in gw.live_state().open_circuits
    calls_before = len(fakes["a"].calls)
    res = gw.generate(GenerateRequest(messages=[{"role": "user", "content": "hi"}]), TenantPolicy(tid), "r2")
    assert res.model == "b/backup" and len(fakes["a"].calls) == calls_before  # provider a skipped while open


def test_explicit_model_failure_does_not_silently_switch(ai_client, tenant, fakes):
    fakes["b"].script["backup"] = [GatewayError(C.provider_error, "boom")]
    _, h = tenant("admin", override=True)
    r = gen(ai_client, h, model="b/backup")
    assert r.status_code == 502 and fakes["a"].calls == []


# ---------------------------------------------------------------- overrides / invalid requests

def test_override_permissions_via_api(ai_client, tenant):
    _, plain = tenant("plain")
    _, admin = tenant("admin", override=True)
    _, limited = tenant("limited", override=True, providers="a")
    assert gen(ai_client, plain, model="b/backup").status_code == 403
    assert gen(ai_client, admin, model="b/backup").json()["model"] == "b/backup"
    assert gen(ai_client, limited, model="b/backup").status_code == 403
    assert gen(ai_client, limited).json()["provider"] == "a"


@pytest.mark.parametrize("kw,status,category", [
    ({"model": "ghost/model"}, 404, "model_not_found"),
    ({"provider": "ghost"}, 404, "model_not_found"),
    ({"model": "a/off"}, 404, "model_not_found"),
    ({"model": "b/backup", "task": "reasoning"}, 422, "unsupported_capability"),
])
def test_invalid_model_or_provider(ai_client, tenant, kw, status, category):
    _, h = tenant("admin", override=True)
    r = gen(ai_client, h, **kw)
    assert r.status_code == status and r.json()["error"]["category"] == category


@pytest.mark.parametrize("body", [
    {"messages": []},
    {"messages": [{"role": "system", "content": "only system"}]},
    {"messages": [{"role": "user", "content": "x"}], "temperature": 5},
    {"messages": [{"role": "robot", "content": "x"}]},
    {"messages": [{"role": "user", "content": "x"}], "task": "embeddings"},
])
def test_schema_validation_errors(ai_client, tenant, body):
    _, h = tenant("t")
    assert ai_client.post("/v1/ai/generate", json=body, headers=h).status_code == 422


# ---------------------------------------------------------------- usage + tenant isolation

def test_usage_recorded_without_inventing_numbers(ai_client, tenant, fakes, settings):
    fakes["a"].script["main"] = [ProviderReply("ok", None, None, "stop")]  # provider reported no tokens
    fakes["b"].script["backup"] = [ProviderReply("ok", 1000, 500, "stop")]
    tid, h = tenant("t")
    gen(ai_client, h, "one", language="en")
    rows = usage_rows(settings, tid)
    assert rows[-1]["input_tokens"] is None and rows[-1]["cost_usd"] is None
    _, admin = tenant("admin", override=True)
    d = gen(ai_client, admin, "two", model="b/backup").json()
    assert d["cost_usd"] == pytest.approx((1000 * 1.0 + 500 * 2.0) / 1e6)
    r = rows[-1]
    assert (r["tenant_id"], r["provider"], r["model"], r["task"], r["status"], r["language"]) == (tid, "a", "a/main", "general", "ok", "en")
    assert r["request_id"] and r["duration_ms"] >= 0


def test_usage_never_stores_prompt_or_completion(ai_client, tenant, settings):
    tid, h = tenant("t")
    gen(ai_client, h, "SECRET-PROMPT-TEXT")
    conn = connect(settings.db_path)
    dump = "\n".join(conn.iterdump())
    assert "SECRET-PROMPT-TEXT" not in dump and "echo:" not in dump


def test_rejected_requests_are_metered_too(ai_client, tenant, settings):
    tid, h = tenant("plain")
    gen(ai_client, h, model="b/backup")
    row = usage_rows(settings, tid)[-1]
    assert (row["attempt"], row["status"], row["error_category"], row["model"]) == (0, "error", "forbidden", None)


def test_usage_endpoint_is_tenant_isolated(ai_client, tenant):
    tid_a, ha = tenant("alpha")
    tid_b, hb = tenant("beta")
    for _ in range(3):
        gen(ai_client, ha)
    gen(ai_client, hb)
    ua, ub = ai_client.get("/v1/ai/usage", headers=ha).json(), ai_client.get("/v1/ai/usage", headers=hb).json()
    assert ua["tenant_id"] == tid_a and ua["totals"]["requests"] == 3 and ua["totals"]["input_tokens"] == 30
    assert ub["tenant_id"] == tid_b and ub["totals"]["requests"] == 1
    assert {r["request_id"] for r in ua["recent"]}.isdisjoint({r["request_id"] for r in ub["recent"]})
    assert ua["by_model"][0]["model"] == "a/main"


# ---------------------------------------------------------------- introspection endpoints

def test_models_providers_health_endpoints(ai_client, tenant, fakes):
    fakes["b"]._configured = False
    fakes["a"].models = {"main"}  # provider a reports 'small' as not installed
    _, h = tenant("t", providers="a")
    models = {m["id"]: m for m in ai_client.get("/v1/ai/models", headers=h).json()["models"]}
    assert models["a/main"]["routable"] and not models["a/off"]["routable"]
    assert models["b/backup"]["allowed"] is False and models["b/backup"]["pricing"]["input_per_mtok"] == 1.0
    providers = {p["name"]: p for p in ai_client.get("/v1/ai/providers", headers=h).json()["providers"]}
    assert providers["a"]["allowed"] and not providers["b"]["allowed"] and providers["b"]["configured"] is False
    health = ai_client.get("/v1/ai/health", headers=h).json()
    assert health["status"] == "ok"  # unconfigured provider b doesn't degrade status
    assert {p["name"]: p["models_missing"] for p in health["providers"]}["a"] == ["a/small"]
    assert ai_client.get("/v1/ai/models", headers=h).json()["models"][1]["routable"] is False  # missing model now skipped


def test_unhandled_errors_do_not_leak_internals(ai_client, tenant, gw, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db password=hunter2 at /srv/secret.py line 3")

    monkeypatch.setattr(gw, "generate", boom)
    _, h = tenant("t")
    r = gen(ai_client, h)
    assert r.status_code == 500
    assert r.json() == {"error": {"category": "internal", "message": "Internal server error", "request_id": r.headers["x-request-id"]}}


def test_unexpected_adapter_exception_is_classified_not_raised(gw, tenant, fakes):
    tid, _ = tenant("t")
    fakes["a"].script["main"] = [RuntimeError("adapter bug")]
    fakes["a"].script["small"] = [RuntimeError("adapter bug")]
    res = gw.generate(GenerateRequest(messages=[{"role": "user", "content": "hi"}]), TenantPolicy(tid), "r")
    assert res.model == "b/backup" and res.attempts[0].status == "provider_error"
