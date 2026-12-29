"""Phase 7: book summary, chapter articles, mind maps, practice bank + mastery, and the educator review queue (no network)."""
import json
import re

import pytest
from fastapi.testclient import TestClient
from test_documents import ingest
from test_studio import FakeVoice, StudioFake, make_app

from app.gateway.providers.base import ProviderReply
from app.knowledge import write as W

LEARNER = "l-test-learner-01"


def book_lines(prompt: str) -> list[str]:
    book = prompt.split("<book>\n")[1].split("\n</book>")[0]
    said = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+|\n", re.sub(r"\[page [^\]]*\]\s*", "", book)) if s.strip()]
    return [s for s in said if len(s.split()) >= 6] or said  # whole-book prompts carry short page summaries


class KnowledgeFake(StudioFake):
    """Answers the knowledge prompts from the chapter's own sentences, plus one invented item each (which must be dropped)."""

    def __init__(self):
        super().__init__()
        self.break_knowledge = False
        self.knowledge_calls: list[str] = []

    def generate(self, call, timeout):
        prompt = next(m.content for m in call.messages if m.role == "user")
        kinds = {"one-paragraph summary": "summary", "explanation article": "article", "Build a mind map": "map", "Write 6 practice questions": "practice"}
        kind = next((k for p, k in kinds.items() if p in prompt), None)
        if kind is None:
            return super().generate(call, timeout)
        self.knowledge_calls.append(kind)
        if self.break_knowledge:
            return ProviderReply("not json")
        lines = book_lines(prompt)
        term = re.findall(r"\w{6,}", " ".join(lines))[0]
        term2 = next(w for w in re.findall(r"\w{6,}", " ".join(lines[1:])) if w.lower() != term.lower())
        fiction = "Unicorns teach quantum gravity on Saturn every weekend."
        if kind == "summary":
            out = {"summary": " ".join(lines[:3] + [fiction]), "tags": [term, "zebracorn"]}
        elif kind == "article":
            out = {"title": "About this chapter", "intro": lines[0], "tags": [term, "zebracorn"], "takeaway": fiction,
                   "sections": [{"heading": f"Idea {i}", "body": s} for i, s in enumerate(lines[:3])] + [{"heading": "Myth", "body": fiction}]}
        elif kind == "map":
            labels = [" ".join(s.split()[:3]) for s in lines[:4]]
            out = {"ideas": [{"label": l, "detail": s} for l, s in zip(labels, lines)] + [{"label": "Purple unicorn kingdom", "detail": fiction}],
                   "relations": [{"source": 0, "target": 1, "label": "leads to"}, {"source": 0, "target": 1, "label": "again"}, {"source": 1, "target": 1, "label": "self"},
                                 {"source": 2, "target": len(labels), "label": "to fiction"}, {"source": 1, "target": 2, "label": "part of"}]}
        else:
            good = [{"question": f"Which word is in the text ({i})?", "options": [term, "zzzz", "qqqq"], "answer": 0, "explanation": lines[0]} for i in range(3)]
            out = {"questions": good + [
                {"question": "Unsupported answer?", "options": ["wwww", "zebracorn"], "answer": 1},            # answer not in the text
                {"question": "Duplicate options?", "options": [term, term], "answer": 0},                       # invalid
                {"question": "Which one does the book name?", "options": [term, term2, "kkkk"], "answer": 1},   # the second answer (0) disagrees
            ]}
        return ProviderReply(json.dumps(out, ensure_ascii=False), 400, 300)


@pytest.fixture
def fake():
    return KnowledgeFake()


@pytest.fixture
def app(settings, fake):
    return make_app(settings, fake, FakeVoice())


@pytest.fixture
def client(app):
    return TestClient(app)


def build(app, client, h, doc_id):
    r = client.post(f"/v1/documents/{doc_id}/knowledge", headers=h)
    assert r.status_code == 202, r.text
    app.state.jobs.drain(120)
    return r.json()["job"]["id"]


@pytest.fixture
def book(app, client, tenant):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    job_id = build(app, client, h, doc_id)
    return doc_id, h, job_id


def test_knowledge_outputs_are_verified_and_cited(app, client, fake, book):
    doc_id, h, job_id = book
    job = client.get(f"/v1/jobs/{job_id}", headers=h).json()
    assert job["status"] == "succeeded" and [s["key"] for s in job["steps"]] == ["summary", "explain", "map", "explainers", "practice"]
    o = client.get(f"/v1/documents/{doc_id}/knowledge", headers=h).json()
    assert "Unicorns" not in o["summary"]["summary"] and "zebracorn" not in o["summary"]["tags"]
    assert o["counts"]["chapters"] == 3 and o["counts"]["sections"] == 9  # 3 supported sections per chapter; the myth is dropped
    assert o["counts"]["ideas"] == 12 and o["counts"]["relations"] == 6   # invented idea, duplicate, self and dangling relations removed

    d = client.get(f"/v1/documents/{doc_id}", headers=h).json()
    for u in d["outline"]:
        a = client.get(f"/v1/documents/{doc_id}/knowledge/articles/{u['id']}", headers=h).json()
        assert a["takeaway"] == "" and a["reading_minutes"] >= 1 and "zebracorn" not in a["tags"] and a["generator"] == "llm"
        cited = [p["page"] for s in a["sections"] for p in s["pages"]]
        assert cited and all(u["start_page"] <= p <= u["end_page"] for p in cited)  # citations computed from the chapter's pages
    ar = client.get(f"/v1/documents/{doc_id}/knowledge/articles/{d['outline'][2]['id']}", headers=h).json()
    assert ar["lang"] == "ar" and re.search("[ء-ي]", ar["sections"][0]["body"])

    m = client.get(f"/v1/documents/{doc_id}/knowledge/mindmap", headers=h).json()
    assert len(m["units"]) == 3 and all("Purple" not in i["label"] for u in m["units"] for i in u["ideas"])
    assert {r["label"] for u in m["units"] for r in u["relations"]} == {"leads to", "part of"}

    bank = client.get(f"/v1/documents/{doc_id}/practice", params={"learner": LEARNER}, headers=h).json()
    gen = 3 * 3  # per chapter: 3 good; unsupported answer, duplicate options and the disagreeing answer are dropped
    book_qs = sum(len(s["content"]["questions"]) for s in client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"] if s["kind"] == "quiz")
    assert bank["total"] == gen + book_qs and bank["mastery"] == 0 and book_qs > 0

    calls = list(fake.knowledge_calls)
    build(app, client, h, doc_id)  # a rerun builds nothing new
    assert fake.knowledge_calls == calls
    assert client.get(f"/v1/documents/{doc_id}/practice", params={"learner": LEARNER}, headers=h).json()["total"] == bank["total"]
    kinds = [e["kind"] for e in client.get(f"/v1/jobs/{job_id}/events", headers=h).json()["events"]]
    assert kinds.count("article_ready") == kinds.count("mindmap_ready") == kinds.count("practice_ready") == 3 and "knowledge_ready" in kinds


def test_practice_rounds_answers_and_mastery(client, book):
    doc_id, h, _ = book
    unit = client.get(f"/v1/documents/{doc_id}", headers=h).json()["outline"][0]["id"]
    r = client.get(f"/v1/documents/{doc_id}/practice/round", params={"learner": LEARNER, "unit": unit, "n": 10}, headers=h).json()["questions"]
    assert 0 < len(r) <= 10 and all(q["unit_id"] == unit and "answer" not in q for q in r)  # answers are not sent with the round
    q = r[0]
    from app.db import connect  # the right answer, for the test only

    right = connect(client.app.state.settings.db_path).execute("SELECT answer FROM practice_questions WHERE id = ?", (q["id"],)).fetchone()[0]
    wrong = client.post(f"/v1/documents/{doc_id}/practice/answers", json={"learner": LEARNER, "question_id": q["id"], "choice": (right + 1) % len(q["options"])}, headers=h).json()
    assert not wrong["correct"] and wrong["answer"] == right and wrong["unit"]["mastered"] == 0 and wrong["unit"]["answered"] == 1
    ok = client.post(f"/v1/documents/{doc_id}/practice/answers", json={"learner": LEARNER, "question_id": q["id"], "choice": right}, headers=h).json()
    assert ok["correct"] and ok["unit"]["mastered"] == 1 and ok["unit"]["mastery"] == round(100 / ok["unit"]["total"])
    nxt = client.get(f"/v1/documents/{doc_id}/practice/round", params={"learner": LEARNER, "unit": unit, "n": 20}, headers=h).json()["questions"]
    assert nxt[-1]["id"] == q["id"]  # mastered questions come last
    other = client.get(f"/v1/documents/{doc_id}/practice", params={"learner": "l-another-device"}, headers=h).json()
    assert other["mastery"] == 0  # mastery is per learner
    assert client.get(f"/v1/documents/{doc_id}/practice", params={"learner": "bad id"}, headers=h).status_code == 422
    assert client.post(f"/v1/documents/{doc_id}/practice/answers", json={"learner": LEARNER, "question_id": "nope", "choice": 0}, headers=h).status_code == 404


def test_review_queue_approve_reject_and_isolation(client, tenant, book):
    doc_id, h, _ = book
    _, h2 = tenant("other")
    q = client.get(f"/v1/documents/{doc_id}/review", headers=h).json()
    types = {i["type"] for i in q["items"]}
    assert {"section", "knowledge", "question"} <= types and q["counts"]["unreviewed"] == len(q["items"])
    article = next(i for i in q["items"] if i["type"] == "knowledge" and i["kind"] == "article")
    assert client.post(f"/v1/documents/{doc_id}/review", json={"type": "knowledge", "id": article["id"], "decision": "approved"}, headers=h).json()["review"] == "approved"

    total = client.get(f"/v1/documents/{doc_id}/practice", params={"learner": LEARNER}, headers=h).json()["total"]
    question = next(i for i in q["items"] if i["type"] == "question")
    r = client.post(f"/v1/documents/{doc_id}/review", json={"type": "question", "id": question["id"], "decision": "rejected", "note": "  wrong \n answer "}, headers=h).json()
    assert r["review"] == "rejected" and r["note"] == "wrong answer"
    assert client.get(f"/v1/documents/{doc_id}/practice", params={"learner": LEARNER}, headers=h).json()["total"] == total - 1
    assert question["id"] not in {x["id"] for x in client.get(f"/v1/documents/{doc_id}/practice/round", params={"learner": LEARNER, "n": 20}, headers=h).json()["questions"]}

    section = next(i for i in q["items"] if i["type"] == "section")
    client.post(f"/v1/documents/{doc_id}/review", json={"type": "section", "id": section["id"], "decision": "rejected"}, headers=h)
    secs = client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"]
    assert next(s for s in secs if s["id"] == section["id"])["review"] == "rejected"  # the reader hides it
    after = client.get(f"/v1/documents/{doc_id}/review", params={"status": "all"}, headers=h).json()["counts"]
    assert (after["approved"], after["rejected"]) == (1, 2)
    assert client.get(f"/v1/documents/{doc_id}/knowledge", headers=h).json()["review"]["unreviewed"] == after["unreviewed"]

    assert client.get(f"/v1/documents/{doc_id}/review", headers=h2).status_code == 404
    assert client.post(f"/v1/documents/{doc_id}/review", json={"type": "question", "id": question["id"], "decision": "approved"}, headers=h2).status_code == 404
    assert client.post(f"/v1/documents/{doc_id}/review", json={"type": "nope", "id": "x", "decision": "approved"}, headers=h).status_code == 422
    assert client.get(f"/v1/documents/{doc_id}/knowledge", headers=h2).status_code == 404
    assert client.get(f"/v1/documents/{doc_id}/practice/round", params={"learner": LEARNER}, headers=h2).status_code == 404


def test_model_failure_falls_back_to_the_books_own_text(app, client, tenant, fake):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    fake.break_knowledge = True
    build(app, client, h, doc_id)
    o = client.get(f"/v1/documents/{doc_id}/knowledge", headers=h).json()
    assert o["summary"]["generator"] == "fallback" and o["summary"]["summary"]
    d = client.get(f"/v1/documents/{doc_id}", headers=h).json()
    a = client.get(f"/v1/documents/{doc_id}/knowledge/articles/{d['outline'][0]['id']}", headers=h).json()
    assert a["generator"] == "fallback" and [s["heading"] for s in a["sections"]] == [l["title"] for l in d["outline"][0]["lessons"]]
    text = " ".join(" ".join(p["text"] for p in d["pages"]).split())
    assert all(" ".join(s["body"].split(".")[0].split()) in text for s in a["sections"])  # the book's own sentences
    assert [u["mindmap"]["ideas"] for u in o["units"]] == [len(u["lessons"]) for u in d["outline"]]  # one idea per lesson
    bank = client.get(f"/v1/documents/{doc_id}/practice", params={"learner": LEARNER}, headers=h).json()
    assert bank["total"] > 0  # the book's exercises are still there
    review = client.get(f"/v1/documents/{doc_id}/review", headers=h).json()["items"]
    assert not [i for i in review if i["type"] == "knowledge"]  # fallback text is the book's, not AI-written


def test_build_requires_an_understood_book_and_verifier_units():
    pages = [{"page_no": 5, "text": "The eyepiece lens magnifies the image.", "summary": ""}, {"page_no": 6, "text": "Cells are the units of life.", "summary": ""}]
    assert W.cite("The eyepiece magnifies the image", pages) == [5]
    assert W.reading_minutes(["word " * 400], "en") == 2
    content, rep = W.verify_map({"ideas": [{"label": "eyepiece lens"}, {"label": "Cells"}, {"label": "units of life"}, {"label": "dragons"}],
                                 "relations": [{"source": 0, "target": 3, "label": "x"}, {"source": 1, "target": 2, "label": "are"}]}, pages)
    assert [i["label"] for i in content["ideas"]] == ["eyepiece lens", "Cells", "units of life"] and content["relations"] == [{"source": 1, "target": 2, "label": "are"}]
    links = W.cross_links([("u1", {"ideas": [{"label": "cell membrane"}]}), ("u2", {"ideas": [{"label": "plant cell wall"}, {"label": "energy"}]})])
    assert links == [{"source": ["u1", 0], "target": ["u2", 0], "shared": ["cell"]}]
