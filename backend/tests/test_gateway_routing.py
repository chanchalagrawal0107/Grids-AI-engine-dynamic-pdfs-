"""Registry + router: pure logic, no I/O."""
import pytest
from conftest import make_registry

from app.gateway.registry import Registry
from app.gateway.router import LiveState, TenantPolicy, detect_language, route
from app.gateway.schemas import ErrorCategory as C, GatewayError, GenerateRequest

ALL = LiveState(configured={"a", "b"})
POLICY = TenantPolicy("t1")
ADMIN = TenantPolicy("t1", allow_override=True)


def req(text="hello", **kw) -> GenerateRequest:
    return GenerateRequest(messages=[{"role": "user", "content": text}], **kw)


def ids(models):
    return [m.id for m in models]


# ---------------------------------------------------------------- registry

def test_shipped_registry_is_valid_and_has_a_default_local_model():
    r = Registry.load()
    qwen = r.get("ollama/qwen3-8b")
    assert qwen and qwen.default and qwen.status == "available" and "reasoning" in qwen.capabilities
    assert r.get("ollama/allam-7b").status == "disabled"  # verified unsafe for learner Arabic (README)


def test_registry_rejects_duplicates_and_undeclared_providers():
    base = make_registry().model_dump()
    with pytest.raises(ValueError):
        Registry.model_validate({**base, "models": base["models"] + [base["models"][0]]})
    with pytest.raises(ValueError):
        Registry.model_validate({**base, "models": [{**base["models"][0], "id": "z/x", "provider": "z"}]})


def test_cost_only_when_tokens_and_pricing_known():
    r = make_registry()
    assert r.get("b/backup").cost(1_000_000, 500_000) == 2.0
    assert r.get("b/backup").cost(None, 10) is None
    assert r.get("a/main").cost(100, 100) is None  # no pricing configured


# ---------------------------------------------------------------- language

@pytest.mark.parametrize("text,lang", [("ما هي الخلية؟", "ar"), ("What is a cell?", "en"), ("اشرح لي DNA من فضلك", "ar"), ("Explain الخلية please", "en")])
def test_detect_language(text, lang):
    assert detect_language(req(text).messages) == lang


# ---------------------------------------------------------------- routing

def test_general_routes_by_provider_priority_then_default_and_excludes_disabled():
    assert ids(route(req(), make_registry(), POLICY, ALL, "en", 100)) == ["a/main", "a/small", "b/backup"]


def test_language_filters_candidates():
    assert ids(route(req(), make_registry(), POLICY, ALL, "ar", 100)) == ["a/main", "b/backup"]  # a/small is en-only


def test_reasoning_requires_capability():
    assert ids(route(req(task="reasoning"), make_registry(), POLICY, ALL, "en", 100)) == ["a/main"]


def test_structured_requires_json():
    r = req(task="structured")
    assert r.response_format == "json"
    assert "a/main" in ids(route(r, make_registry(), POLICY, ALL, "en", 100))


def test_unconfigured_provider_and_open_circuit_and_missing_model_are_skipped():
    reg = make_registry()
    assert ids(route(req(), reg, POLICY, LiveState(configured={"b"}), "en", 100)) == ["b/backup"]
    assert ids(route(req(), reg, POLICY, LiveState(configured={"a", "b"}, open_circuits={"a"}), "en", 100)) == ["b/backup"]
    assert ids(route(req(), reg, POLICY, LiveState(configured={"a", "b"}, unavailable_models={"a/main"}), "en", 100)) == ["a/small", "b/backup"]


def test_fallback_list_bounded_by_max_fallbacks():
    assert len(route(req(), make_registry(max_fallbacks=0), POLICY, ALL, "en", 100)) == 1


def test_preferred_language_moves_model_up_within_provider():
    reg = make_registry()
    reg.models[1].languages.add("ar")
    reg.models[1].preferred_languages = {"ar"}
    assert ids(route(req(), reg, POLICY, ALL, "ar", 100))[0] == "a/small"
    assert ids(route(req(), reg, POLICY, ALL, "en", 100))[0] == "a/main"


def test_context_limit_excludes_small_windows():
    long = "x" * 12_000  # ~4800 estimated tokens > 4000 window of provider a models
    assert ids(route(req(long), make_registry(), POLICY, ALL, "en", 100)) == ["b/backup"]


def test_tenant_provider_allow_list_applies_to_routing():
    assert ids(route(req(), make_registry(), TenantPolicy("t", providers={"b"}), ALL, "en", 100)) == ["b/backup"]


# ---------------------------------------------------------------- overrides and errors

def err(r, policy=ADMIN, live=ALL, lang="en"):
    with pytest.raises(GatewayError) as e:
        route(r, make_registry(), policy, live, lang, 100)
    return e.value.category


def test_override_requires_permission():
    assert err(req(model="b/backup"), policy=POLICY) == C.forbidden
    assert err(req(provider="b"), policy=POLICY) == C.forbidden


def test_explicit_model_has_no_silent_fallback_by_default():
    assert ids(route(req(model="b/backup"), make_registry(), ADMIN, ALL, "en", 100)) == ["b/backup"]
    assert ids(route(req(model="b/backup", allow_fallback=True), make_registry(), ADMIN, ALL, "en", 100)) == ["b/backup", "a/main", "a/small"]


def test_provider_override_restricts_routing():
    assert ids(route(req(provider="b"), make_registry(), ADMIN, ALL, "en", 100)) == ["b/backup"]


def test_override_cannot_bypass_tenant_provider_allow_list():
    restricted = TenantPolicy("t", allow_override=True, providers={"a"})
    assert err(req(model="b/backup"), policy=restricted) == C.forbidden
    assert err(req(provider="b"), policy=restricted) == C.forbidden


@pytest.mark.parametrize("kwargs,lang,category", [
    ({"model": "nope/x"}, "en", C.model_not_found),
    ({"provider": "nope"}, "en", C.model_not_found),
    ({"model": "a/off"}, "en", C.model_not_found),
    ({"model": "a/small"}, "ar", C.unsupported_capability),
    ({"model": "b/backup", "task": "reasoning"}, "en", C.unsupported_capability),
    ({"model": "a/main", "provider": "b"}, "en", C.invalid_request),
])
def test_invalid_overrides(kwargs, lang, category):
    assert err(req(**kwargs), lang=lang) == category


def test_explicit_model_on_unconfigured_provider():
    assert err(req(model="b/backup"), live=LiveState(configured={"a"})) == C.provider_unavailable


def test_no_candidates_distinguishes_unsupported_from_unavailable():
    assert err(req(task="reasoning"), policy=POLICY, live=LiveState(configured={"b"})) == C.provider_unavailable
    assert err(req(task="reasoning"), policy=TenantPolicy("t", providers={"b"})) == C.unsupported_capability
