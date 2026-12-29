"""Phase 8 (Matn mode): estimate before start, upload options + chained outputs, legal articles, interactive explainers, exports."""
import io
import json
import re
import shutil
import zipfile
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from test_documents import BOOK
from test_knowledge import KnowledgeFake, book_lines
from test_studio import FakeVoice, make_app

from app.db import connect
from app.gateway.providers.base import ProviderReply
from app.knowledge import explainers as X
from app.documents.extract import extract_document
from app.text import article_heading

REGULATION = Path(__file__).resolve().parents[1] / "demo" / "model-workplace-regulation.pdf"
ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")


class MatnFake(KnowledgeFake):
    """KnowledgeFake + the explainer prompt: one calculator using a number from the chapter, one with an invented number."""

    def generate(self, call, timeout):
        prompt = next(m.content for m in call.messages if m.role == "user")
        if "That explainer was rejected" in call.messages[-1].content:  # the repair round: answer with a valid formula
            self.knowledge_calls.append("repair")
            fixed = json.loads(next(m.content for m in reversed(call.messages) if m.role == "assistant"))
            return ProviderReply(json.dumps({**fixed, "formula": fixed["formula"].replace(" units", "")}), 100, 50)
        if "interactive explainers" not in prompt:
            return super().generate(call, timeout)
        self.knowledge_calls.append("explainers")
        book = prompt.split("<book>\n")[1]
        cited = (re.findall(r"one of: ([^,.\n]+)", prompt) or [""])[0].strip()
        n = re.search(r"\d+", cited)
        if n:  # numbers from the cited article's own text (up to the next article)
            at = re.search(rf"(?:Article|المادة)\s*\(?\s*{n.group()}\b", book)
            book = re.split(r"(?:Article|المادة)\s*\(?\s*\d+", book[at.end():])[0] if at else ""
        nums = sorted(X.numbers_in(" ".join(book_lines("<book>\n" + book + "\n</book>"))) - X.FREE_NUMBERS)
        if not nums:
            return ProviderReply(json.dumps({"explainers": []}), 100, 10)
        calc = {"kind": "calculator", "title": "Try it", "article": cited, "inputs": [{"name": "amount", "label": "Amount", "unit": "", "min": 0, "max": 1000, "default": 2}],
                "formula": f"amount * {nums[0]:g}", "result_label": "Result", "result_unit": ""}
        broken = {**calc, "title": "Needs repair", "formula": f"amount * {nums[0]:g} units"}  # invalid syntax, fixable
        return ProviderReply(json.dumps({"explainers": [calc, {**calc, "title": "Invented", "formula": "amount * 987.5"}, broken]}), 300, 100)


@pytest.fixture
def fake():
    return MatnFake()


@pytest.fixture
def app(settings, fake):
    return make_app(settings, fake, FakeVoice())


@pytest.fixture
def client(app):
    return TestClient(app)


def upload(client, h, data, **form):
    return client.post("/v1/documents", files={"file": ("doc.pdf", data, "application/pdf")}, data=form, headers=h)


# ---------------------------------------------------------------- articles (R3-11)


def test_one_unit_of_chapters_is_promoted():
    from app.documents.understand import Outline, OutlineLesson, OutlineUnit, promote_chapters

    o = Outline(units=[OutlineUnit(title="Model Regulation", start_page=1, lessons=[OutlineLesson(title="Contents", start_page=2),
                OutlineLesson(title="Chapter One: General", start_page=3), OutlineLesson(title="الفصل الثاني: الإجازات", start_page=5)])])
    assert [(u.title, u.start_page) for u in promote_chapters(o).units] == [("Chapter One: General", 3), ("الفصل الثاني: الإجازات", 5)]
    textbook = Outline(units=[OutlineUnit(title="Unit 1", start_page=4, lessons=[OutlineLesson(title="Lesson 1.1", start_page=5), OutlineLesson(title="Lesson 1.2", start_page=6)])])
    assert promote_chapters(textbook) == textbook


def test_article_headings_and_mirrored_brackets():
    assert article_heading("Article 5 – Overtime") == (5, "Article 5", "Overtime")
    assert article_heading("المادة (13) مكافأة نهاية الخدمة") == (13, "المادة 13", "مكافأة نهاية الخدمة")
    assert article_heading("مادة ٤: التعريفات") == (4, "المادة 4", "التعريفات")
    assert article_heading("Articles 1 to 3") is None and article_heading("المواد 12 إلى 15") is None
    heads = [b.text for b in extract_document(str(REGULATION))[5].blocks if b.kind == "heading"]
    assert heads[1] == "المادة (12) مهلة الإشعار"  # brackets around a number in a right-to-left line are drawn mirrored


def test_regulation_articles_index_and_chunk_citations(app, client, tenant):
    _, h = tenant("office")
    r = upload(client, h, REGULATION.read_bytes(), audience="general", outputs="none")
    assert r.status_code == 202, r.text
    app.state.jobs.drain(60)
    doc = r.json()["document"]["id"]
    arts = client.get(f"/v1/documents/{doc}/articles", headers=h).json()["articles"]
    assert [a["number"] for a in arts] == list(range(1, 16))
    assert {a["number"]: a["page"] for a in arts}[5] == 4 and arts[12]["label"] == "المادة 13" and arts[12]["page"] == 6
    assert arts[4]["title"] == "Overtime"
    conn = connect(app.state.settings.db_path)
    chunks = {r["article"]: r["text"] for r in conn.execute("SELECT article, text FROM chunks WHERE document_id = ?", (doc,))}
    assert "150%" in chunks["Article 5"] and "30" in chunks["المادة 12"]
    from app.tutor.retrieval import hybrid_search

    hits = hybrid_search(conn, r.json()["document"]["id"] and conn.execute("SELECT tenant_id FROM documents WHERE id = ?", (doc,)).fetchone()[0], doc, "overtime paid", None, None)
    assert hits["chunks"][0]["article"] == "Article 5"  # tutor citations carry the article
    d = client.get(f"/v1/documents/{doc}", headers=h).json()
    assert [u["title"] for u in d["outline"]] == ["Chapter One: General Provisions", "Chapter Two: Working Hours and Rest", "Chapter Three: Leave",
                                                  "الفصل الرابع: إنهاء العمل والأجور"]  # chapters are the units
    assert d["audience"] == "general" and d["outputs"] == [] and not client.get(f"/v1/documents/{doc}/sections", headers=h).json()["sections"]  # activities not chosen


# ---------------------------------------------------------------- estimate before start (R3-01)


def test_estimate_before_upload(client, tenant):
    _, h = tenant("school")
    est = client.post("/v1/documents/estimate", files={"file": ("b.pdf", BOOK.read_bytes(), "application/pdf")}, headers=h).json()
    assert est["pages"] == 20 and est["chars"] > 10000 and est["models"]["chat"] == "a/main" and est["models"]["speech"] == "v/voice"
    items = {i["output"]: i for i in est["items"]}
    assert set(items) == {"understand", "activities", "knowledge", "lesson_videos", "book_video", "dialogues"} and items["understand"]["required"]
    assert not est["priced"] and items["understand"]["cost_usd"] is None  # local model: no rate card, never a guessed price
    assert items["understand"]["model_calls"] == 22 and items["dialogues"]["tts_chars"] > 0 and items["knowledge"]["minutes"] > 0
    assert client.get("/v1/documents", headers=h).json()["documents"] == []  # nothing stored

    _, hb = tenant("priced", providers="b")  # tenant limited to the priced model
    priced = {i["output"]: i for i in client.post("/v1/documents/estimate", files={"file": ("b.pdf", BOOK.read_bytes(), "application/pdf")}, headers=hb).json()["items"]}
    u = priced["understand"]
    assert u["cost_usd"] == round((u["input_tokens"] * 1.0 + u["output_tokens"] * 2.0) / 1e6, 4)  # b/backup rate card: $1 in, $2 out per M tokens
    assert priced["dialogues"]["cost_usd"] is None  # no speech model for this tenant: unknown, not zero
    assert client.post("/v1/documents/estimate", files={"file": ("x.pdf", b"hello", "application/pdf")}, headers=h).status_code == 415


@ffmpeg
def test_upload_options_queue_the_chosen_outputs(app, client, tenant):
    _, h = tenant("school")
    assert upload(client, h, BOOK.read_bytes(), audience="martian").status_code == 422
    assert upload(client, h, BOOK.read_bytes(), outputs="knowledge,hologram").status_code == 422
    r = upload(client, h, BOOK.read_bytes(), audience="general", outputs="knowledge,book_video")
    doc = r.json()["document"]["id"]
    app.state.jobs.drain(240)
    d = client.get(f"/v1/documents/{doc}", headers=h).json()
    assert d["audience"] == "general" and d["outputs"] == ["knowledge", "book_video"]
    assert client.get(f"/v1/documents/{doc}/sections", headers=h).json()["sections"] == []  # activities were not chosen
    events = client.get(f"/v1/jobs/{r.json()['document']['job']['id']}/events", headers=h).json()["events"]
    assert next(e for e in events if e["kind"] == "outputs_queued")["data"]["outputs"] == ["knowledge", "book_video"]
    k = client.get(f"/v1/documents/{doc}/knowledge", headers=h).json()
    assert k["job"]["status"] == "succeeded" and k["counts"]["chapters"] == 3
    media = client.get(f"/v1/documents/{doc}/media", headers=h).json()["media"]
    assert [(m["kind"], m["status"]) for m in media] == [("book_video", "ready")]
    assert client.get(f"/v1/documents/{doc}", headers=h).json()["job"]["id"] == r.json()["document"]["job"]["id"]  # still follows ingest


# ---------------------------------------------------------------- interactive explainers (R3-06)


ART = [{"number": 5, "label": "Article 5", "title": "Overtime", "text": "Overtime is paid at 150% of the normal hourly wage. It may not exceed 12 hours in one week.",
        "page": 4, "page_label": "3"},
       {"number": 6, "label": "Article 6", "title": "Daily rest break", "text": "A worker who works more than 5 consecutive hours is entitled to a rest break of at least 1 hour.",
        "page": 4, "page_label": "3"}]
INPUTS = [{"name": "hours", "label": "Hours", "unit": "h", "min": 0, "max": 20, "default": 6}, {"name": "wage", "label": "Wage", "unit": "", "min": 0, "max": 100, "default": 10}]


def test_explainer_specs_are_parsed_grounded_and_safe():
    for bad in ['__import__("os").system("x")', "hours ** 2", "wage.real", "[hours]", "lambda: 1", "nope + 1", "hours if wage else 1"]:
        with pytest.raises(X.BadExpression):
            X.parse(bad, {"hours", "wage"})
    tree, nums = X.parse("min(hours, 12) * wage * 1.5", {"hours", "wage"})
    assert nums == {12.0, 1.5} and X.evaluate(tree, {"hours": 20, "wage": 10}) == 180.0

    calc = {"kind": "calculator", "title": "Overtime pay", "article": "Article 5", "inputs": INPUTS, "formula": "min(hours, 12) * wage * 1.5", "result_label": "Pay"}
    spec, why = X.verify(calc, ART, [])
    assert why == "ok" and spec["citation"] == {"article": "Article 5", "article_title": "Overtime", "page": 4, "page_label": "3"} and spec["tree"]["op"] == "*"
    assert "numbers not in the cited text" in X.verify({**calc, "formula": "hours * wage * 1.75"}, ART, [])[1]
    assert X.verify({**calc, "article": "Article 9"}, ART, [])[1] == "cites no article of this chapter"
    assert X.verify({**calc, "article": "Article 6"}, ART, [])[0] is None  # 12 and 1.5 are not in Article 6
    assert "names" in X.verify({**calc, "inputs": INPUTS + INPUTS[:1]}, ART, [])[1]

    rule = {"kind": "rule_check", "title": "Rest break", "article": "Article 6", "inputs": INPUTS[:1], "rules": [{"when": "hours > 5", "message": "A 1 hour break is due."}]}
    assert X.verify(rule, ART, [])[0]["rules"][0]["tree"] == {"op": ">", "args": [{"var": "hours"}, {"num": 5.0}]}
    assert "true or false" in X.verify({**rule, "rules": [{"when": "hours + 5", "message": "x"}]}, ART, [])[1]

    loop = {"kind": "decision", "title": "Break?", "article": "Article 6", "start": "a",
            "nodes": [{"id": "a", "question": "More than 5 consecutive hours?", "yes": "b", "no": "a"}, {"id": "b", "outcome": "A rest break of at least 1 hour."}]}
    assert "loop" in X.verify(loop, ART, [])[1]
    flow = {**loop, "nodes": [loop["nodes"][0] | {"no": "c"}, loop["nodes"][1], {"id": "c", "outcome": "No rest break is due."}]}
    assert X.verify(flow, ART, [])[0]["start"] == "a"
    table = {"kind": "comparison", "title": "Rules", "article": "Article 5", "columns": ["Rule", "Limit"], "rows": [["Overtime pay", "150%"], ["Overtime per week", "12 hours"]]}
    assert X.verify(table, ART, [])[1] == "ok" and "not in the cited text" in X.verify({**table, "rows": [["Overtime pay", "175%"], ["Overtime", "12 hours"]]}, ART, [])[1]
    # a textbook without articles cites the page that best supports the explainer
    pages = [{"page_no": 11, "label": "8", "text": "Kinetic energy of a 2 kg ball moving at 3 m/s is 9 J."}]
    spec, _ = X.verify({**calc, "article": "", "formula": "hours * 2", "title": "Kinetic energy"}, [], pages)
    assert spec["citation"] == {"article": None, "article_title": None, "page": 11, "page_label": "8"}


def test_explainers_built_with_knowledge_reviewed_and_exported(app, client, tenant, fake):
    _, h = tenant("office")
    _, h2 = tenant("other")
    r = upload(client, h, REGULATION.read_bytes(), audience="general", outputs="knowledge")
    doc = r.json()["document"]["id"]
    app.state.jobs.drain(120)
    xs = client.get(f"/v1/documents/{doc}/knowledge/explainers", headers=h).json()["explainers"]
    assert xs and all(x["title"] in ("Try it", "Needs repair") and x["kind"] == "calculator" for x in xs)  # the invented number was rejected every time
    assert {x["title"] for x in xs} == {"Try it", "Needs repair"} and "repair" in fake.knowledge_calls  # a syntax error is repaired once, then verified
    assert all(x["citation"]["article"] for x in xs)  # the regulation's explainers cite articles
    conn = connect(app.state.settings.db_path)
    reports = [json.loads(m[0])["explainers"] for m in conn.execute("SELECT meta FROM knowledge WHERE document_id = ? AND kind = 'article'", (doc,))]
    assert all(rp["proposed"] in (0, 3) for rp in reports) and any(rp.get("repaired") for rp in reports) and any("numbers not in the cited text" in j["reason"] for rp in reports for j in rp["rejected"])
    calls = fake.knowledge_calls.count("explainers")
    client.post(f"/v1/documents/{doc}/knowledge", headers=h)
    app.state.jobs.drain(60)
    assert fake.knowledge_calls.count("explainers") == calls  # a rerun proposes nothing new

    item = next(i for i in client.get(f"/v1/documents/{doc}/review", headers=h).json()["items"] if i["type"] == "explainer")
    assert client.post(f"/v1/documents/{doc}/review", json={"type": "explainer", "id": item["id"], "decision": "rejected"}, headers=h).json()["review"] == "rejected"
    assert len(client.get(f"/v1/documents/{doc}/knowledge/explainers", headers=h).json()["explainers"]) == len(xs) - 1

    # exports (R3-09)
    with conn:  # a hostile title must come out escaped in the offline site
        conn.execute("UPDATE documents SET title = ? WHERE id = ?", ("<script>alert(1)</script> Rules", doc))
    files = {f["name"]: f for f in client.get(f"/v1/documents/{doc}/exports", headers=h).json()["files"]}
    assert {"site.zip", "document.md", "document.json", "annotated.pdf", "images.zip"} <= set(files)
    md = client.get(files["document.md"]["url"])
    assert md.status_code == 200 and "## Articles" in md.text and "**Article 5** Overtime" in md.text
    data = client.get(files["document.json"]["url"]).json()
    assert len(data["articles"]) == 15 and data["explainers"] and data["practice"] and data["document"]["audience"] == "general"
    pdf = pymupdf.open(stream=client.get(files["annotated.pdf"]["url"]).content, filetype="pdf")
    assert sum(len(list(p.annots())) for p in pdf) >= 1  # explainer notes on their article's page
    imgs = zipfile.ZipFile(io.BytesIO(client.get(files["images.zip"]["url"]).content))
    assert len([n for n in imgs.namelist() if n.startswith("pages/")]) == 6
    site = zipfile.ZipFile(io.BytesIO(client.get(files["site.zip"]["url"]).content))
    names = set(site.namelist())
    assert {"index.html", "chapter-1.html", "map.html", "style.css", "explainers.js"} <= names
    index = site.read("index.html").decode()
    assert "<script>alert(1)" not in index and "&lt;script&gt;alert(1)&lt;/script&gt;" in index
    assert 'data-explainer="' in "".join(site.read(n).decode() for n in names if n.startswith("chapter-"))
    assert client.get(files["site.zip"]["url"].replace("sig=", "sig=x")).status_code == 403
    assert client.get(files["site.zip"]["url"].replace("site.zip", "..%2Fsource.pdf")).status_code == 404
    assert client.get(f"/v1/documents/{doc}/exports", headers=h2).status_code == 404
