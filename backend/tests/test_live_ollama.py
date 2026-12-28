"""Live smoke tests against the real local Ollama. Opt-in: LIVE_OLLAMA=1 pytest tests/test_live_ollama.py"""
import os
import re

import pytest
from pydantic import BaseModel

from app.db import connect, migrate
from app.gateway.providers import build_providers
from app.gateway.registry import Registry
from app.gateway.router import TenantPolicy
from app.gateway.schemas import GenerateRequest
from app.gateway.service import Gateway

pytestmark = pytest.mark.skipif(os.environ.get("LIVE_OLLAMA") != "1", reason="set LIVE_OLLAMA=1 to run against local Ollama")

POLICY = TenantPolicy("live", providers={"ollama"})


@pytest.fixture(scope="module")
def live_gw(tmp_path_factory):
    db = tmp_path_factory.mktemp("live") / "g.db"
    conn = connect(db)
    migrate(conn)
    conn.execute("INSERT INTO tenants (id, name, api_key_hash) VALUES ('live', 'live', 'x')")
    conn.commit()
    registry = Registry.load()
    gw = Gateway(registry, build_providers(list(registry.providers)), db)
    assert gw.health()["providers"][0]["ok"], "Ollama is not running"
    return gw


def ask(gw, text, **kw):
    return gw.generate(GenerateRequest(messages=[{"role": "user", "content": text}], **kw), POLICY, "live-req")


def test_english(live_gw):
    r = ask(live_gw, "Name the basic unit of life in one word.", max_tokens=50, temperature=0)
    assert r.model == "ollama/qwen3-8b" and "cell" in r.content.lower()
    assert r.usage.input_tokens and r.usage.output_tokens


def test_arabic(live_gw):
    r = ask(live_gw, "ما هي الوحدة الأساسية للحياة؟ أجب بكلمة واحدة.", max_tokens=50, temperature=0)
    assert r.language == "ar" and re.search(r"[؀-ۿ]", r.content)
    assert "خلي" in r.content  # خلية / الخلية


def test_structured_json_arabic(live_gw):
    class Meta(BaseModel):
        title: str
        keywords: list[str]

    r = live_gw.generate(
        GenerateRequest(messages=[{"role": "user", "content": "أعطني عنوانًا وثلاث كلمات مفتاحية لدرس عن المجهر."}], language="ar", max_tokens=200, temperature=0),
        POLICY, "live-json", schema_model=Meta,
    )
    assert re.search(r"[؀-ۿ]", r.data["title"]) and len(r.data["keywords"]) >= 1


def test_reasoning(live_gw):
    r = ask(live_gw, "A lens magnifies 40x and another 15x. Total magnification? Answer with the number only.", task="reasoning", temperature=0)
    assert "600" in r.content
