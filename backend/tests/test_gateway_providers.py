"""Adapter tests: interface compliance + each provider against mocked transports (no network, no credentials)."""
import json

import httpx
import pytest

from app.gateway.providers import ADAPTERS, BedrockProvider, OllamaProvider, OpenAIProvider, build_providers
from app.gateway.providers.base import Provider, ProviderCall, redact
from app.gateway.schemas import ErrorCategory as C, GatewayError, Message

AR = "ما هي الخَلِيَّةُ؟"  # diacritics must survive byte-for-byte
AR_ANSWER = "الخَلِيَّةُ هي الوَحْدَةُ الأسَاسِيَّةُ للحياة."


def call(**kw) -> ProviderCall:
    base = dict(model="m", messages=[Message(role="system", content="sys"), Message(role="user", content=AR)], temperature=0.2, max_tokens=64)
    return ProviderCall(**{**base, **kw})


def mock(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


# ---------------------------------------------------------------- interface compliance

@pytest.mark.parametrize("name", sorted(ADAPTERS))
def test_every_adapter_implements_the_provider_protocol(name):
    kwargs = {"client": object()} if name == "bedrock" else {}
    adapter = ADAPTERS[name](**kwargs)
    assert isinstance(adapter, Provider)
    assert adapter.name == name
    ok, detail = adapter.configured()
    assert isinstance(ok, bool) and isinstance(detail, str)


def test_build_providers_rejects_unknown():
    with pytest.raises(ValueError):
        build_providers(["ollama", "nope"])


def test_redact_masks_credentials():
    s = redact("bad key sk-abcdef123456 and AKIAABCDEFGHIJKLMNOP and Bearer xyz.123 gk_secretsecret")
    assert "sk-abc" not in s and "AKIA" not in s and "xyz.123" not in s and "gk_secret" not in s


# ---------------------------------------------------------------- Ollama

def test_ollama_request_shape_and_reply():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": AR_ANSWER}, "prompt_eval_count": 12, "eval_count": 7, "done_reason": "stop"})

    p = OllamaProvider("http://ollama", transport=mock(handler))
    schema = {"type": "object", "required": ["a"]}
    reply = p.generate(call(json_mode=True, json_schema=schema, reasoning=False, options={"think": True, "num_ctx": 8192}), timeout=5)
    assert reply.text == AR_ANSWER and (reply.input_tokens, reply.output_tokens, reply.finish_reason) == (12, 7, "stop")
    assert seen["messages"][1]["content"] == AR
    assert seen["format"] == schema and seen["think"] is False and seen["stream"] is False
    assert seen["options"] == {"num_predict": 64, "temperature": 0.2, "num_ctx": 8192}


def test_ollama_omits_think_for_models_without_it():
    seen = {}
    p = OllamaProvider("http://o", transport=mock(lambda r: (seen.update(json.loads(r.content)), httpx.Response(200, json={"message": {"content": "x"}}))[1]))
    reply = p.generate(call(json_mode=True), timeout=5)
    assert "think" not in seen and seen["format"] == "json"
    assert reply.input_tokens is None  # not reported -> stays unknown, never invented


@pytest.mark.parametrize("status,category", [(404, C.model_not_found), (500, C.provider_unavailable), (400, C.invalid_request), (429, C.rate_limited)])
def test_ollama_http_errors_are_classified(status, category):
    p = OllamaProvider("http://o", transport=mock(lambda r: httpx.Response(status, json={"error": "boom"})))
    with pytest.raises(GatewayError) as e:
        p.generate(call(), timeout=5)
    assert e.value.category == category


def test_ollama_timeout_and_connection_errors():
    def slow(r):
        raise httpx.ReadTimeout("slow", request=r)

    def down(r):
        raise httpx.ConnectError("refused", request=r)

    with pytest.raises(GatewayError) as e:
        OllamaProvider("http://o", transport=mock(slow)).generate(call(), timeout=1)
    assert e.value.category == C.timeout
    with pytest.raises(GatewayError) as e:
        OllamaProvider("http://o", transport=mock(down)).generate(call(), timeout=1)
    assert e.value.category == C.provider_unavailable


def test_ollama_health_lists_models_and_never_raises():
    ok = OllamaProvider("http://o", transport=mock(lambda r: httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]}))).health()
    assert ok.ok and ok.models == {"qwen3:8b"}

    def down(r):
        raise httpx.ConnectError("x", request=r)

    assert OllamaProvider("http://o", transport=mock(down)).health().ok is False


# ---------------------------------------------------------------- OpenAI

def test_openai_request_shape_and_reply():
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"] = req.headers["authorization"]
        seen["url"] = str(req.url)
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": AR_ANSWER}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 20, "completion_tokens": 9}})

    p = OpenAIProvider(api_key="sk-test-123456", base_url="https://api.example/v1", transport=mock(handler))
    reply = p.generate(call(json_mode=True, json_schema={"type": "object"}), timeout=5)
    assert reply.text == AR_ANSWER and (reply.input_tokens, reply.output_tokens) == (20, 9)
    assert seen["url"] == "https://api.example/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test-123456"
    assert seen["response_format"]["type"] == "json_schema" and seen["max_completion_tokens"] == 64
    assert seen["messages"][1]["content"] == AR


def test_openai_json_object_mode_without_schema():
    seen = {}
    p = OpenAIProvider(api_key="k", transport=mock(lambda r: (seen.update(json.loads(r.content)), httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}))[1]))
    p.generate(call(json_mode=True), timeout=5)
    assert seen["response_format"] == {"type": "json_object"}


def test_openai_auth_error_never_echoes_body_or_key():
    p = OpenAIProvider(api_key="sk-live-SECRET99", transport=mock(lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key provided: sk-live-SECRET99"}})))
    with pytest.raises(GatewayError) as e:
        p.generate(call(), timeout=5)
    assert e.value.category == C.provider_auth and "SECRET" not in e.value.message


def test_openai_unconfigured_fails_fast_without_network():
    def explode(r):
        raise AssertionError("network must not be used")

    p = OpenAIProvider(api_key="", transport=mock(explode))
    assert p.configured()[0] is False
    with pytest.raises(GatewayError) as e:
        p.generate(call(), timeout=5)
    assert e.value.category == C.provider_auth


@pytest.mark.parametrize("status,category", [(429, C.rate_limited), (503, C.provider_unavailable), (404, C.model_not_found)])
def test_openai_http_errors_are_classified(status, category):
    p = OpenAIProvider(api_key="k", transport=mock(lambda r: httpx.Response(status, text="err")))
    with pytest.raises(GatewayError) as e:
        p.generate(call(), timeout=5)
    assert e.value.category == category


# ---------------------------------------------------------------- Bedrock

class FakeBedrock:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.kwargs = result, error, None

    def converse(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.result


class FakeClientError(Exception):
    """Shape-compatible with botocore.exceptions.ClientError."""

    def __init__(self, code):
        super().__init__(f"An error occurred ({code})")
        self.response = {"Error": {"Code": code, "Message": "x"}}


def test_bedrock_converse_shape_and_reply():
    client = FakeBedrock({"output": {"message": {"content": [{"text": AR_ANSWER}]}}, "usage": {"inputTokens": 30, "outputTokens": 11}, "stopReason": "end_turn"})
    reply = BedrockProvider(region="us-east-1", client=client).generate(call(), timeout=5)
    assert reply.text == AR_ANSWER and (reply.input_tokens, reply.output_tokens, reply.finish_reason) == (30, 11, "end_turn")
    k = client.kwargs
    assert k["modelId"] == "m" and k["system"] == [{"text": "sys"}]
    assert k["messages"] == [{"role": "user", "content": [{"text": AR}]}]
    assert k["inferenceConfig"] == {"maxTokens": 64, "temperature": 0.2}


@pytest.mark.parametrize("code,category", [
    ("ThrottlingException", C.rate_limited), ("AccessDeniedException", C.provider_auth), ("ResourceNotFoundException", C.model_not_found),
    ("ValidationException", C.invalid_request), ("ModelTimeoutException", C.timeout), ("ServiceUnavailableException", C.provider_unavailable),
    ("SomethingNew", C.provider_error),
])
def test_bedrock_errors_are_classified(code, category):
    with pytest.raises(GatewayError) as e:
        BedrockProvider(region="r", client=FakeBedrock(error=FakeClientError(code))).generate(call(), timeout=5)
    assert e.value.category == category


def test_bedrock_read_timeout_is_classified():
    class ReadTimeoutError(Exception):
        pass

    with pytest.raises(GatewayError) as e:
        BedrockProvider(region="r", client=FakeBedrock(error=ReadTimeoutError())).generate(call(), timeout=5)
    assert e.value.category == C.timeout


def test_bedrock_reports_unconfigured_without_crashing(monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    ok, detail = BedrockProvider().configured()
    assert ok is False and detail  # boto3 missing or region unset: either way a clear reason
