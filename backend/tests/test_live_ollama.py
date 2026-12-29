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
VOICES = __import__("pathlib").Path(__file__).resolve().parents[2] / "data" / "voices"  # python -m piper_tts.download_voices --download-dir data/voices ...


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
    assert r.language == "ar" and re.search(r"[\u0600-\u06FF]", r.content)
    assert "خلي" in r.content  # خلية / الخلية


def test_structured_json_arabic(live_gw):
    class Meta(BaseModel):
        title: str
        keywords: list[str]

    r = live_gw.generate(
        GenerateRequest(messages=[{"role": "user", "content": "أعطني عنوانًا وثلاث كلمات مفتاحية لدرس عن المجهر."}], language="ar", max_tokens=200, temperature=0),
        POLICY, "live-json", schema_model=Meta,
    )
    assert re.search(r"[\u0600-\u06FF]", r.data["title"]) and len(r.data["keywords"]) >= 1


def test_reasoning(live_gw):
    r = ask(live_gw, "A lens magnifies 40x and another 15x. Total magnification? Answer with the number only.", task="reasoning", temperature=0)
    assert "600" in r.content


def test_ingest_demo_book_end_to_end(tmp_path):
    """Phase 3+4 acceptance on real qwen3: upload -> structure, search index and playable activities (~9-10 min)."""
    from pathlib import Path

    from fastapi.testclient import TestClient

    from app.auth import create_tenant
    from app.config import Settings
    from app.main import create_app

    os.environ.setdefault("PIPER_VOICES_DIR", str(VOICES))
    s = Settings()
    s.data_dir, s.db_path = tmp_path, tmp_path / "g.db"
    app = create_app(s)
    conn = connect(s.db_path)
    _, key = create_tenant(conn, "live-school")
    conn.close()
    c, h = TestClient(app), {"Authorization": f"Bearer {key}"}
    book = Path(__file__).resolve().parents[1] / "demo" / "science-and-life-part-1.pdf"
    doc = c.post("/v1/documents", files={"file": (book.name, book.read_bytes(), "application/pdf")}, headers=h).json()["document"]
    app.state.jobs.drain(1800)
    d = c.get(f"/v1/documents/{doc['id']}", headers=h).json()
    assert d["status"] == "needs_review" and d["flagged_pages"] == 1  # the scanned worksheet
    assert (d["grade"], d["part"], d["units"], d["lessons"]) == (8, 1, 3, 8)
    assert sum(bool(p["summary"]) for p in d["pages"]) >= 18
    assert re.search(r"[\u0600-\u06FF]", d["pages"][15]["summary"])  # Arabic page summarised in Arabic
    hits = c.get(f"/v1/documents/{doc['id']}/search", params={"q": "الكتل الهوائية"}, headers=h).json()["results"]
    assert hits[0]["page"] == 16
    # Phase 4: activities built by rules + the real model, all ready, model-written ones validated or fallen back
    secs = c.get(f"/v1/documents/{doc['id']}/sections", headers=h).json()["sections"]
    kinds = {k: sum(s["kind"] == k for s in secs) for k in ("video", "game", "quiz", "dialogue", "listen")}
    assert all(s["status"] == "ready" for s in secs) and kinds["video"] == 7 and kinds["game"] == 5 and kinds["quiz"] >= 6
    assert sum(s["generator"] == "llm" for s in secs) >= 15
    quiz = next(s for s in secs if s["page"] == 18 and s["kind"] == "quiz")
    assert quiz["content"]["questions"][0]["options"] == ["صحراء حارة", "محيط بارد", "يابسة باردة"]  # printed choices kept
    # Phase 5: the tutor answers from the book with citations and declines off-topic questions (vectors built in the index step)
    sid = c.post(f"/v1/documents/{doc['id']}/tutor/sessions", json={}, headers=h).json()["id"]
    def ask(q):
        return c.post(f"/v1/tutor/sessions/{sid}/messages", json={"content": q, "stream": False}, headers=h).json()
    en = ask("What does the objective lens do?")
    assert not en["meta"]["refused"] and 5 in [x["page"] for x in en["citations"]] and en["meta"]["retrieval"]["mode"] == "hybrid"
    ar = ask("ما الأداة التي تقيس سرعة الرياح؟")
    assert 17 in [x["page"] for x in ar["citations"]] and re.search(r"[\u0600-\u06FF]", ar["content"])
    assert ask("Who painted the Mona Lisa?")["meta"]["refused"]
    # Phase 6: a narrated lesson video (Piper voice, answer-checked question) and an Arabic two-voice dialogue
    lesson, unit = d["outline"][0]["lessons"][0]["id"], d["outline"][2]["id"]
    vid = c.post(f"/v1/documents/{doc['id']}/media", json={"kind": "lesson_video", "scope_id": lesson}, headers=h).json()["id"]
    dia = c.post(f"/v1/documents/{doc['id']}/media", json={"kind": "dialogue", "scope_id": unit}, headers=h).json()["id"]
    app.state.jobs.drain(1800)
    v = c.get(f"/v1/media/{vid}", headers=h).json()
    assert v["status"] == "ready" and v["lang"] == "en" and 30_000 <= v["duration_ms"] <= 75_000 and v["score"] >= 50 and "16:9" in v["files"]
    assert c.get(v["files"]["16:9"]).headers["content-type"] == "video/mp4" and v["scenes"][0]["kind"] == "start"
    a = c.get(f"/v1/media/{dia}", headers=h).json()
    assert a["status"] == "ready" and a["lang"] == "ar" and {s["speaker"] for s in a["scenes"]} == {"hala", "zaid"} and "audio" in a["files"]

    # Phase 7: summary, chapter articles, mind maps and the practice bank on real qwen3, all verified
    assert c.post(f"/v1/documents/{doc['id']}/knowledge", headers=h).status_code == 202
    app.state.jobs.drain(2400)
    k = c.get(f"/v1/documents/{doc['id']}/knowledge", headers=h).json()
    assert k["job"]["status"] == "succeeded" and k["summary"]["summary"] and k["counts"]["chapters"] == 3
    assert k["counts"]["ideas"] >= 9 and k["counts"]["questions"] >= 20
    art = c.get(f"/v1/documents/{doc['id']}/knowledge/articles/{d['outline'][2]['id']}", headers=h).json()
    assert art["lang"] == "ar" and len(art["sections"]) >= 2 and all(15 <= p["page"] <= 18 for s in art["sections"] for p in s["pages"])

@pytest.mark.skipif(not VOICES.is_dir(), reason="no Piper voices in data/voices")
def test_piper_voices_have_measured_word_timings():
    from app.gateway.providers.piper import PiperProvider

    opts, p = Registry.load().get("piper/local").options, PiperProvider(VOICES)
    for voice, lang, text in [("hala", "en", "Hello my friends! The eyepiece is the lens you look through."),
                              ("hala", "ar", "الكتلة الهوائية هي جسم ضخم من الهواء متشابه في درجة الحرارة والرطوبة."), ("zaid", "ar", "طيب يا هالة، شو يعني كتلة هوائية؟")]:
        r = p.speak("piper", text, lang, voice, opts, 60)
        assert not r.marks_estimated and len(r.marks) == len(text.split()) and r.audio[:4] == b"RIFF", (voice, lang)
        assert all(a["end_ms"] <= b["start_ms"] for a, b in zip(r.marks, r.marks[1:]))
