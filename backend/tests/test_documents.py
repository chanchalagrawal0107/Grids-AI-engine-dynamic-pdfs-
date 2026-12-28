"""E03 pipeline + API with a prompt-aware fake model (no network). Uses the original demo textbook."""
import json
import re
import time
from pathlib import Path

import pymupdf
import pytest
from conftest import make_registry
from fastapi.testclient import TestClient

from app.gateway.providers.base import ProviderHealth, ProviderReply
from app.gateway.schemas import ErrorCategory as C, GatewayError
from app.gateway.service import Gateway
from app.main import create_app

BOOK = Path(__file__).resolve().parents[1] / "demo" / "science-and-life-part-1.pdf"

GOOD_OUTLINE = {"units": [
    {"title": "Unit 1: The Cell and Life", "start_page": 4, "lessons": [
        {"title": "Lesson 1.1 Microscopes: A Window on a Tiny World", "start_page": 5}, {"title": "Lesson 1.2 Inside the Cell", "start_page": 6},
        {"title": "Lesson 1.3 How Cells Divide", "start_page": 8}]},
    {"title": "Unit 2: Energy in Motion", "start_page": 10, "lessons": [
        {"title": "Lesson 2.1 Kinetic Energy", "start_page": 11}, {"title": "Lesson 2.2 Potential Energy", "start_page": 12},
        {"title": "Lesson 2.3 Conservation of Energy", "start_page": 13}]},
    {"title": "الوحدة الثالثة: الطقس والمناخ", "start_page": 15, "lessons": [
        {"title": "الدرس 3.1 الكتل الهوائية والجبهات", "start_page": 16}, {"title": "الدرس 3.2 أدوات الرصد الجوي", "start_page": 17}]},
]}
IDENTITY = {"title": "Science and Life", "title_alt": "العلوم والحياة", "subject_en": "Science", "subject_ar": "العلوم", "grade": 8, "part": 1, "languages": ["en", "ar"]}


class BookFake:
    """Answers by prompt type. Set .outline, .identity, .fail_summary_pages or .down to script behaviour."""

    name = "a"

    def __init__(self):
        self.outline, self.identity, self.down, self.fail_create = GOOD_OUTLINE, IDENTITY, False, False
        self.fail_summary_pages: set[str] = set()
        self.calls: list[str] = []

    def configured(self):
        return True, "fake"

    def health(self):
        return ProviderHealth(True, "fake")

    def generate(self, call, timeout):
        prompt = next(m.content for m in call.messages if m.role == "user")  # the original task, also during JSON repair
        if self.down:
            raise GatewayError(C.provider_unavailable, "fake provider down")
        if "Summarise this textbook page" in prompt:
            label = prompt.split("printed page ")[1].split(")")[0]
            self.calls.append(f"summary:{label}")
            if label in self.fail_summary_pages:
                return ProviderReply("not json at all")
            arabic = "Arabic" in prompt.split("words, in ")[1][:8]
            return ProviderReply(json.dumps({"summary": "ملخص الصفحة" if arabic else f"Summary of page {label}.", "page_type": "lesson"}, ensure_ascii=False), 50, 20)
        if "Identify this textbook" in prompt:
            self.calls.append("identify")
            return ProviderReply(json.dumps(self.identity, ensure_ascii=False), 300, 60)
        if "Group the book into units" in prompt:
            self.calls.append("outline")
            return ProviderReply(json.dumps(self.outline, ensure_ascii=False), 500, 200)
        if self.fail_create:
            return ProviderReply("not json")
        # Activity prompts: answer with content taken from the prompt itself (a well-grounded model).
        if "narrated explainer video" in prompt:
            self.calls.append("video")
            caption = re.search(r'Figure caption: "([^"]*)"', prompt).group(1)
            labels = [l for l in re.search(r"Figure labels: (.*?)\. Give", prompt).group(1).split(", ") if l and l != "none"]
            slides = [{"label": "Look", "narration": caption}] + [{"label": l[:40], "narration": l} for l in labels[:3]]
            if len(slides) < 2:
                slides.append({"label": "Again", "narration": caption})
            return ProviderReply(json.dumps({"title": caption[:80] or "Video", "slides": slides}, ensure_ascii=False), 300, 120)
        if "multiple-choice" in prompt:
            self.calls.append("quiz")
            items = re.findall(r"^\[(\d+)\] (.*?)(?:  CHOICES: (\[.*\]))?$", prompt, re.M)
            if items:
                qs = []
                for i, text, choices in items:
                    opts = json.loads(choices.replace("'", '"')) if choices else [f"{text[:20]} A", f"{text[:20]} B", f"{text[:20]} C"]
                    qs.append({"source_index": int(i), "question": text, "options": opts, "answer": 1 % len(opts), "explanation": text})
            else:
                row = prompt.split("TABLE:\n")[1].split("\n")[1].split(" | ")
                qs = [{"source_index": -1, "question": "Which value appears in the table?", "options": [row[0], "zzz", "qqq"], "answer": 0, "explanation": row[0]}]
            return ProviderReply(json.dumps({"title": "Quiz", "questions": qs}, ensure_ascii=False), 400, 200)
        if "open discussion questions" in prompt:
            self.calls.append("dialogue")
            n = len(re.findall(r"^\[\d+\] ", prompt, re.M))
            return ProviderReply(json.dumps({"title": "Let's talk", "ideas": [f"Idea {i + 1}" for i in range(n)]}), 200, 50)
        if "I didn't understand" in prompt:
            self.calls.append("explain")
            text = prompt.split("<page>\n")[1].split("\n</page>")[0]
            return ProviderReply(json.dumps({"explanation": text[:200]}, ensure_ascii=False), 200, 60)
        raise AssertionError("unexpected prompt")


@pytest.fixture
def fake():
    return BookFake()


@pytest.fixture
def app(settings, fake):
    registry = make_registry()
    gw = Gateway(registry, {"a": fake, "b": BookFake()}, settings.db_path, sleep=lambda s: None)
    gw.providers["b"].down = True  # only provider "a" answers; fallback to b fails as unavailable
    return create_app(settings, gateway=gw)


@pytest.fixture
def client(app):
    return TestClient(app)


def upload(client, headers, data=None, name="book.pdf"):
    return client.post("/v1/documents", files={"file": (name, data if data is not None else BOOK.read_bytes(), "application/pdf")}, headers=headers)


def ingest(app, client, headers):
    r = upload(client, headers)
    assert r.status_code == 202, r.text
    app.state.jobs.drain(60)
    doc = r.json()["document"]
    return doc["id"], doc["job"]["id"]


# ---------------------------------------------------------------- happy path


def test_full_ingest(app, client, tenant, fake):
    _, h = tenant("school")
    doc_id, job_id = ingest(app, client, h)
    job = client.get(f"/v1/jobs/{job_id}", headers=h).json()
    assert job["status"] == "succeeded" and [s["status"] for s in job["steps"]] == ["done"] * 7

    d = client.get(f"/v1/documents/{doc_id}", headers=h).json()
    assert d["status"] == "needs_review" and d["flagged_pages"] == 1  # the scanned worksheet
    assert (d["title"], d["grade"], d["part"], d["subject_en"], d["languages"]) == ("Science and Life", 8, 1, "Science", ["ar", "en"])
    assert d["units"] == 3 and d["lessons"] == 8 and d["outline_meta"]["source"] == "llm"
    u1, u2, u3 = d["outline"]
    assert (u1["start_page"], u1["end_page"], u3["end_page"]) == (4, 9, 18)  # unit 3 stops before the glossary (p19)
    assert [(l["start_page"], l["end_page"]) for l in u1["lessons"]] == [(5, 5), (6, 7), (8, 8)]  # p9 review stays in the unit only
    assert u3["lessons"][-1]["end_page"] == 17  # Arabic unit review (p18) excluded from the last lesson
    assert u3["lessons"][0]["title"] == "الدرس 3.1 الكتل الهوائية والجبهات"

    pages = d["pages"]
    assert len(pages) == 20 and pages[0]["label"] == "i" and pages[3]["label"] == "1"
    assert pages[4]["summary"] == "Summary of page 2." and pages[15]["summary"] == "ملخص الصفحة"
    assert pages[19]["flags"] == ["scanned_no_text_layer"] and pages[19]["summary"] is None
    assert "summary:17" not in fake.calls  # no model call for the scanned page


def test_event_log_supports_replay(app, client, tenant):
    _, h = tenant("school")
    _, job_id = ingest(app, client, h)
    events = client.get(f"/v1/jobs/{job_id}/events", headers=h).json()["events"]
    kinds = [e["kind"] for e in events]
    assert kinds[0] == "job_started" and kinds[-1] == "job_finished"
    assert [e["step"] for e in events if e["kind"] == "step_started"] == ["open", "read", "identify", "segment", "index", "cut", "create"]
    assert sum(k == "page_opened" for k in kinds) == 20 and sum(k == "page_read" for k in kinds) == 19
    assert next(e for e in events if e["kind"] == "page_flagged")["data"]["reason"] == "scanned_no_text_layer"
    seg = next(e for e in events if e["kind"] == "segmented")["data"]
    assert seg["lessons"] == 8 and len(seg["units"]) == 3
    assert all(a["ts"] <= b["ts"] for a, b in zip(events, events[1:]))
    tail = client.get(f"/v1/jobs/{job_id}/events", params={"after": events[-3]["id"]}, headers=h).json()["events"]
    assert [e["id"] for e in tail] == [e["id"] for e in events[-2:]]


def test_page_detail_blocks(app, client, tenant):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    p = client.get(f"/v1/documents/{doc_id}/pages/5", headers=h).json()
    kinds = [b["kind"] for b in p["blocks"]]
    assert {"heading", "box", "figure", "caption", "table", "list_item"} <= set(kinds)
    table = next(b for b in p["blocks"] if b["kind"] == "table")
    assert table["meta"]["rows"][3] == ["10x", "40x", "400x"] and len(table["bbox"]) == 4
    assert p["summary_meta"]["prompt_version"] and p["summary_meta"]["model"] == "a/main"


def test_search_english_and_arabic_with_citations(app, client, tenant):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)

    def hits(q):
        return client.get(f"/v1/documents/{doc_id}/search", params={"q": q}, headers=h).json()["results"]

    mag = hits("total magnification")
    lesson_hit = next(x for x in mag[:3] if x["page"] == 5)  # the lesson page ranks in the top 3 (the review page also matches)
    assert lesson_hit["label"] == "2" and lesson_hit["lesson"].startswith("Lesson 1.1")
    for q in ("الكتل الهوائية", "الكُتَلُ الهوائيّةُ", "الكتله"):  # diacritics and ta-marbuta normalised
        res = hits(q)
        assert res and res[0]["page"] == 16 and res[0]["lesson"] == "الدرس 3.1 الكتل الهوائية والجبهات", q
    assert hits("البارومتر")[0]["page"] in (17, 19)
    assert hits("zzzqqq") == []
    assert client.get(f"/v1/documents/{doc_id}/search", params={"q": '"; DROP TABLE chunks; --'}, headers=h).status_code == 200


# ---------------------------------------------------------------- AI failure handling


def test_hallucinated_outline_rejected_and_heuristic_used(app, client, tenant, fake):
    fake.outline = {"units": [{"title": "Unit 1: Photosynthesis Secrets", "start_page": 4, "lessons": [{"title": "Lesson 1: Magic plants", "start_page": 5}]}]}
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    d = client.get(f"/v1/documents/{doc_id}", headers=h).json()
    assert d["outline_meta"]["source"] == "heuristic" and "does not match a heading" in d["outline_meta"]["rejected_reason"]
    assert d["lessons"] == 8 and d["outline"][0]["lessons"][1]["title"] == "Lesson 1.2 Inside the Cell"


def test_llm_off_by_one_page_is_snapped_to_the_real_heading(app, client, tenant, fake):
    outline = json.loads(json.dumps(GOOD_OUTLINE))
    outline["units"][1]["lessons"][0]["start_page"] = 12  # actually p11; p12 is the next lesson's page
    outline["units"][1]["lessons"][1]["start_page"] = 13
    outline["units"][1]["lessons"][2]["start_page"] = 14
    fake.outline = outline
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    u2 = client.get(f"/v1/documents/{doc_id}", headers=h).json()["outline"][1]
    assert [l["start_page"] for l in u2["lessons"]] == [11, 12, 13]


def test_page_summary_failure_flags_page_but_job_succeeds(app, client, tenant, fake):
    fake.fail_summary_pages = {"3"}
    _, h = tenant("school")
    doc_id, job_id = ingest(app, client, h)
    assert client.get(f"/v1/jobs/{job_id}", headers=h).json()["status"] == "succeeded"
    page = client.get(f"/v1/documents/{doc_id}", headers=h).json()["pages"][5]
    assert page["label"] == "3" and page["flags"] == ["summary_failed"] and page["summary"] is None


def test_provider_down_fails_job_then_retry_resumes(app, client, tenant, fake):
    fake.down = True
    _, h = tenant("school")
    doc_id, job_id = ingest(app, client, h)
    job = client.get(f"/v1/jobs/{job_id}", headers=h).json()
    assert job["status"] == "failed" and "provider_unavailable" in job["error"] and job["steps"][0]["status"] == "done"
    assert client.get(f"/v1/documents/{doc_id}", headers=h).json()["status"] == "failed"

    fake.down = False
    app.state.gateway._open_until.clear()  # the breaker would keep skipping the provider for 30 s; simulate that time passing
    assert client.post(f"/v1/jobs/{job_id}/retry", headers=h).status_code == 202
    app.state.jobs.drain(60)
    job = client.get(f"/v1/jobs/{job_id}", headers=h).json()
    assert job["status"] == "succeeded" and job["attempts"] == 2
    events = client.get(f"/v1/jobs/{job_id}/events", headers=h).json()["events"]
    assert any(e["kind"] == "step_skipped" and e["step"] == "open" for e in events)  # extraction not redone
    assert client.post(f"/v1/jobs/{job_id}/retry", headers=h).status_code == 409  # only failed jobs


def test_resume_does_not_repeat_finished_summaries(app, client, tenant, fake):
    _, h = tenant("school")
    doc_id, job_id = ingest(app, client, h)
    before = list(fake.calls)
    conn = app.state.jobs  # rerun the same job as if interrupted after reading
    from app.db import connect
    db = connect(app.state.settings.db_path)
    with db:
        db.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job_id,))
    conn.retry(db, job_id)
    conn.drain(60)
    new_calls = fake.calls[len(before):]
    assert new_calls == []  # every finished step is skipped (identify/outline/activities are idempotent too)


# ---------------------------------------------------------------- uploads


def test_duplicate_upload_is_idempotent(app, client, tenant):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    r = upload(client, h)
    assert r.status_code == 200 and r.json()["duplicate"] is True and r.json()["document"]["id"] == doc_id
    assert len(client.get("/v1/documents", headers=h).json()["documents"]) == 1


def test_upload_validation(app, client, tenant, settings, tmp_path):
    _, h = tenant("school")
    assert upload(client, h, b"hello, not a pdf").status_code == 415
    assert upload(client, h, b"%PDF-1.7 garbage").status_code == 422
    enc = tmp_path / "enc.pdf"
    d = pymupdf.open()
    d.new_page()
    d.save(enc, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    d.close()
    r = upload(client, h, enc.read_bytes())
    assert r.status_code == 422 and "Password" in r.json()["detail"]
    app.state.settings.max_upload_bytes = 1000
    assert upload(client, h).status_code == 413
    assert client.post("/v1/documents", headers=h).status_code == 422  # no file


# ---------------------------------------------------------------- tenant isolation + images + delete


def test_tenant_isolation(app, client, tenant):
    _, ha = tenant("alpha")
    _, hb = tenant("beta")
    doc_id, job_id = ingest(app, client, ha)
    for path in (f"/v1/documents/{doc_id}", f"/v1/documents/{doc_id}/pages/1", f"/v1/documents/{doc_id}/search?q=cell",
                 f"/v1/jobs/{job_id}", f"/v1/jobs/{job_id}/events"):
        assert client.get(path, headers=hb).status_code == 404, path
    assert client.delete(f"/v1/documents/{doc_id}", headers=hb).status_code == 404
    assert client.post(f"/v1/jobs/{job_id}/retry", headers=hb).status_code == 404
    assert client.get("/v1/documents", headers=hb).json()["documents"] == []
    # Same file uploaded by another tenant is a separate document, not a cross-tenant duplicate.
    r = upload(client, hb)
    assert r.status_code == 202 and r.json()["document"]["id"] != doc_id
    assert client.get("/v1/documents", headers={}).status_code == 401


def test_signed_page_images(app, client, tenant):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    page = client.get(f"/v1/documents/{doc_id}", headers=h).json()["pages"][0]
    r = client.get(page["thumb_url"])  # no auth header: the signature authorises it
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert pymupdf.Pixmap(r.content).width == 160
    assert client.get(page["image_url"]).status_code == 200
    assert client.get(page["thumb_url"].replace("sig=", "sig=0")).status_code == 403
    expired = app.state.storage.sign(*client.get(f"/v1/documents/{doc_id}", headers=h).json()["pages"] and ("x", doc_id), ttl_s=-5)
    assert client.get(f"/v1/documents/{doc_id}/pages/1/image?size=thumb&exp={expired['exp']}&sig={expired['sig']}").status_code == 403
    other = app.state.storage.sign("another-tenant", doc_id)  # a valid signature for the wrong tenant
    assert client.get(f"/v1/documents/{doc_id}/pages/1/image?size=thumb&exp={other['exp']}&sig={other['sig']}").status_code == 403


def test_delete_removes_rows_files_and_index(app, client, tenant, settings):
    tid, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    folder = app.state.storage.doc_dir(tid, doc_id)
    assert folder.exists()
    assert client.delete(f"/v1/documents/{doc_id}", headers=h).status_code == 204
    assert not folder.exists() and client.get(f"/v1/documents/{doc_id}", headers=h).status_code == 404
    from app.db import connect
    db = connect(settings.db_path)
    assert db.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'cell'").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 0


def test_job_runner_resumes_interrupted_jobs_on_startup(settings, tenant, fake):
    tid, h = tenant("school")
    registry = make_registry()
    gw = Gateway(registry, {"a": fake, "b": BookFake()}, settings.db_path, sleep=lambda s: None)
    app1 = create_app(settings, gateway=gw)
    c1 = TestClient(app1)
    app1.state.jobs.handlers["ingest_document"] = lambda ctx: time.sleep(0.01)  # first process "crashes" before doing work
    from app.db import connect
    r = upload(c1, h)
    app1.state.jobs.drain(10)
    db = connect(settings.db_path)
    job_id = r.json()["document"]["job"]["id"]
    with db:
        db.execute("UPDATE jobs SET status = 'running' WHERE id = ?", (job_id,))  # as if killed mid-run
    app2 = create_app(settings, gateway=gw)  # restart: runner picks the job up again
    app2.state.jobs.drain(60)
    assert db.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()[0] == "succeeded"


def test_printed_grade_and_part_fill_or_override_the_model(app, client, tenant, fake):
    fake.identity = {**IDENTITY, "grade": 7, "part": None}  # model misreads the grade and misses the part
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    d = client.get(f"/v1/documents/{doc_id}", headers=h).json()
    assert (d["grade"], d["part"]) == (8, 1) and d["identity_meta"]["from_printed_text"] == ["grade", "part"]


def test_identity_falls_back_to_heuristic_when_model_output_is_unusable(app, client, tenant, fake):
    fake.identity = {"nonsense": True}
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    d = client.get(f"/v1/documents/{doc_id}", headers=h).json()
    assert d["identity_meta"]["source"] == "heuristic" and (d["title"], d["grade"], d["part"]) == ("Science and Life – Part 1", 8, 1)
