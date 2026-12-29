"""E04: section cutting, activity generation/validation, sections + progress API (no network)."""
from collections import Counter
from pathlib import Path

import pytest
from test_documents import BookFake, app, client, fake, ingest  # noqa: F401  (fixtures reused)

from app.documents.extract import extract_document
from app.learning import generate as G
from app.learning.cut import cut_page, is_open, parse_choices, table_pairs

BOOK = str(Path(__file__).resolve().parents[1] / "demo" / "science-and-life-part-1.pdf")
LEARNER = "learner-0001"


@pytest.fixture(scope="module")
def cuts():
    pages = extract_document(BOOK)
    out, ctx = {}, {}
    for p in pages[3:18]:  # the three units
        blocks = [dict(id=i, kind=b.kind, level=b.level, text=b.text, bbox=list(b.bbox), meta=b.meta) for i, b in enumerate(p.blocks)]
        out[p.page_no] = cut_page(p.page_no, blocks, ctx)
    return out


# ---------------------------------------------------------------- cutting rules


def test_rules_unit():
    assert is_open("3. Why must light pass through the slide?") and is_open("صف صفات كتلة هوائية")
    assert not is_open("Name two structures found in plant cells") and not is_open("ما الأداة التي تقيس الضغط الجوي؟")
    assert parse_choices("Mitosis produces: (a) one cell (b) two identical cells (c) four different cells") == (
        "Mitosis produces:", ["one cell", "two identical cells", "four different cells"])
    assert parse_choices("فوق: (أ) صحراء حارة (ب) محيط بارد (ج) يابسة باردة")[1] == ["صحراء حارة", "محيط بارد", "يابسة باردة"]
    assert table_pairs([["Structure", "Plant", "Animal"], ["Membrane", "Yes", "Yes"], ["Wall", "Yes", "No"], ["Nucleus", "Yes", "Yes"]]) is None
    cols, pairs = table_pairs([["الأداة", "ما تقيسه", "الوحدة"], ["ميزان", "الحرارة", "س"], ["بارومتر", "الضغط", "ه"], ["مقياس", "المطر", "م"]])
    assert cols == ["الأداة", "ما تقيسه"] and pairs[1] == ["بارومتر", "الضغط"]  # prefers the descriptive column


def test_page_sections_follow_the_rules(cuts):
    p5 = [(d.kind, d.reason) for d in cuts[5]]
    assert ("listen", "key_term") in p5 and ("video", "picture_needs_explaining") in p5
    assert ("game", "pairs_to_match") in p5 and p5[-1] == ("quiz", "definite_questions")
    assert [d.kind for d in cuts[7]] == ["quiz"]  # exercises continuing from p6 keep their heading context
    assert [d.kind for d in cuts[9]] == ["quiz", "quiz", "dialogue"]  # choose / true-false / think deeper
    assert cuts[9][0].source["items"][0]["choices"] == ["eyepiece", "stage", "objective lens"]
    game = next(d for d in cuts[16] if d.kind == "game")
    assert game.source["columns"] == ["النوع", "مكان التكوّن"] and len(game.source["pairs"]) == 4
    assert next(d for d in cuts[6] if d.title == "Comparing plant and animal cells").kind == "quiz"  # yes/no table: not pairs
    video = next(d for d in cuts[5] if d.kind == "video")
    assert video.source["labels"][0] == "Eyepiece (10x)" and len(video.bbox) == 4
    kinds = Counter(d.kind for ds in cuts.values() for d in ds)
    assert kinds["video"] == 7 and kinds["game"] == 5 and kinds["quiz"] >= 8 and kinds["dialogue"] >= 2


# ---------------------------------------------------------------- validation of model output


PAGE = "The objective lens is close to the specimen. The eyepiece is the lens you look through. The stage holds the slide."


def test_video_drops_ungrounded_slides_and_falls_back():
    out = G.VideoOut(title="Microscope", slides=[
        G.Slide(label="Eyepiece", narration="The eyepiece is the lens you look through."),
        G.Slide(label="Stage", narration="The stage holds the slide."),
        G.Slide(label="Wrong", narration="Microscopes were invented on Mars by robots."),
    ])
    content = G.validate_video(out, {"caption": "Parts of a microscope", "labels": ["Eyepiece", "Stage"]}, PAGE)
    assert [s["label"] for s in content["slides"]] == ["Eyepiece", "Stage"] and content["slides"][0]["unsupported"] == []
    sneaky = G.VideoOut(title="x", slides=[G.Slide(label="a", narration="The stage holds the slide and algae."), G.Slide(label="b", narration="The eyepiece is the lens you look through.")])
    assert G.validate_video(sneaky, {"caption": "", "labels": []}, PAGE)["slides"][0]["unsupported"] == ["algae"]  # flagged for review
    bad = G.VideoOut(title="x", slides=[G.Slide(label="a", narration="Dragons breathe fire daily."), G.Slide(label="b", narration="Volcanoes sing songs.")])
    assert G.validate_video(bad, {"caption": "", "labels": []}, PAGE) is None


def test_quiz_keeps_printed_choices_and_rejects_bad_questions():
    items = [{"text": "The part of a microscope that holds the slide is the:", "choices": ["eyepiece", "stage", "objective lens"]},
             {"text": "Which lens is closest to the specimen?", "choices": []}]
    out = G.QuizOut(title="Q", questions=[
        G.QuizQuestion(source_index=0, question="The part of a microscope that holds the slide is the:", options=["Stage", "Eyepiece", "Mirror"], answer=0),
        G.QuizQuestion(source_index=1, question="Which lens is closest to the specimen?", options=["objective lens", "eyepiece", "mirror"], answer=0, explanation="The objective lens is close to the specimen."),
        G.QuizQuestion(source_index=1, question="duplicate", options=["a", "b"], answer=0),
        G.QuizQuestion(source_index=7, question="out of range", options=["a", "b"], answer=0),
    ])
    content = G.validate_quiz(out, items, [], PAGE)
    q0, q1 = content["questions"]
    assert q0["options"] == ["eyepiece", "stage", "objective lens"] and q0["answer"] == 1  # mapped onto the printed order
    assert q1["answer"] == 0 and q1["support"] == 1.0 and len(content["questions"]) == 2
    unsupported = G.QuizOut(title="Q", questions=[G.QuizQuestion(source_index=1, question="Which lens is closest to the specimen?", options=["objective lens", "eyepiece"], answer=0,
                                                                   explanation="Gravity is 9.8 newtons per kilogram everywhere in galaxies.")])
    assert G.validate_quiz(unsupported, items, [], PAGE)["questions"][0]["explanation"] == ""  # not read to children
    rephrased = G.QuizOut(title="Q", questions=[G.QuizQuestion(source_index=1, question="What is your favourite colour?", options=["red", "blue"], answer=0)])
    assert G.validate_quiz(rephrased, items, [], PAGE) is None


def test_table_quiz_answer_must_come_from_the_table():
    rows = [["Structure", "Plant", "Animal"], ["Cell wall", "Yes", "No"]]
    ok = G.QuizOut(title="Q", questions=[G.QuizQuestion(source_index=-1, question="Which structure is missing in animal cells?", options=["Cell wall", "Heart", "Leaf"], answer=0)])
    bad = G.QuizOut(title="Q", questions=[G.QuizQuestion(source_index=-1, question="Which?", options=["Cell wall", "Heart", "Leaf"], answer=1)])
    assert G.validate_quiz(ok, [], rows, "") and G.validate_quiz(bad, [], rows, "") is None


def test_dialogue_needs_one_idea_per_question_and_fallbacks():
    items = [{"text": "Why?", "choices": []}, {"text": "How?", "choices": []}]
    assert G.validate_dialogue(G.DialogueOut(title="t", ideas=["only one"]), items) is None
    assert G.validate_dialogue(G.DialogueOut(title="t", ideas=["a", "b"]), items)["questions"][1] == {"question": "How?", "idea": "b", "choices": []}
    kind, content = G.fallback_content("quiz", "Exercises", "", {"items": items})
    assert kind == "dialogue" and content["questions"][0]["idea"] is None
    kind, content = G.fallback_content("video", "Microscope", "", {"caption": "Figure 1.1 parts", "labels": ["Stage"]})
    assert kind == "video" and [s["narration"] for s in content["slides"]] == ["Figure 1.1 parts", "Stage"]


# ---------------------------------------------------------------- pipeline + API


def test_ingest_builds_sections_and_replay_events(app, client, tenant, fake):  # noqa: F811
    _, h = tenant("school")
    doc_id, job_id = ingest(app, client, h)
    secs = client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"]
    kinds = Counter(s["kind"] for s in secs)
    assert kinds["video"] == 7 and kinds["game"] == 5 and kinds["quiz"] >= 8 and all(s["status"] == "ready" for s in secs)
    video = next(s for s in secs if s["kind"] == "video" and s["page"] == 5)
    assert video["content"]["slides"][0]["narration"] == "Figure 1.1 The main parts of a compound microscope." and video["generator"] == "llm"
    assert video["ai_generated"] and video["review"] == "unreviewed"
    game = next(s for s in secs if s["kind"] == "game" and s["page"] == 16)
    assert game["generator"] == "rules" and game["content"]["pairs"][0] == {"left": "قطبية قارية", "right": "فوق يابسة باردة"}
    quiz = next(s for s in secs if s["page"] == 18)
    assert quiz["content"]["questions"][0]["options"] == ["صحراء حارة", "محيط بارد", "يابسة باردة"]
    assert next(s for s in secs if s["page"] == 5)["lesson_id"]  # lesson pages carry their lesson
    img = client.get(video["crop_url"])
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
    assert client.get(video["crop_url"].replace("sig=", "sig=x")).status_code == 403

    events = client.get(f"/v1/jobs/{job_id}/events", headers=h).json()["events"]
    cut_pages = [e["data"]["page"] for e in events if e["kind"] == "page_cut"]
    assert 5 in cut_pages and 19 not in cut_pages and 20 not in cut_pages  # glossary and scanned sheet are not cut
    created = [e for e in events if e["kind"] == "section_created"]
    assert len(created) == len(secs) and created[0]["data"]["content"]
    assert next(e for e in events if e["kind"] == "book_ready")["data"]["counts"]["game"] == 5


def test_model_failure_degrades_to_fallback_activities(app, client, tenant, fake):  # noqa: F811
    fake.fail_create = True
    _, h = tenant("school")
    doc_id, job_id = ingest(app, client, h)
    assert client.get(f"/v1/jobs/{job_id}", headers=h).json()["status"] == "succeeded"
    secs = client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"]
    assert all(s["status"] == "ready" for s in secs)
    assert {s["generator"] for s in secs if s["kind"] in ("listen", "game") and s["reason"] != "table_to_check"} == {"rules"}  # a table quiz falls back to a read-out
    assert all(s["generator"] == "fallback" for s in secs if s["kind"] == "video")
    assert not any(s["kind"] == "quiz" for s in secs)  # quizzes without validated options became discussions


def test_reprocess_upgrades_a_phase3_book_without_repeating_work(app, client, tenant, fake):  # noqa: F811
    from app.db import connect
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    db = connect(app.state.settings.db_path)
    with db:
        db.execute("DELETE FROM sections WHERE document_id = ?", (doc_id,))  # as if processed before Phase 4
    before = list(fake.calls)
    r = client.post(f"/v1/documents/{doc_id}/process", headers=h)
    assert r.status_code == 202
    app.state.jobs.drain(60)
    new = fake.calls[len(before):]
    assert not any(c.startswith(("summary", "identify", "outline")) for c in new) and "video" in new
    assert client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"]
    events = client.get(f"/v1/jobs/{r.json()['job']['id']}/events", headers=h).json()["events"]
    kinds = Counter(e["kind"] for e in events)
    assert kinds["page_opened"] == 20 and kinds["page_read"] == 19 and kinds["identified"] == 1 and kinds["segmented"] == 1  # replay stays complete
    assert client.get(f"/v1/documents/{doc_id}", headers=h).json()["status"] == "needs_review"


def test_progress_and_stars(app, client, tenant, fake):  # noqa: F811
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    secs = client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"]
    lesson = secs[0]["lesson_id"] or next(s["lesson_id"] for s in secs if s["lesson_id"])
    in_lesson = [s for s in secs if s["lesson_id"] == lesson]
    url = f"/v1/documents/{doc_id}/progress"
    assert client.get(url, params={"learner": LEARNER}, headers=h).json()["lessons"][lesson] == {"done": 0, "total": len(in_lesson), "stars": 0}
    for s in in_lesson[:-1]:
        r = client.put(url, json={"learner": LEARNER, "section_id": s["id"], "score": 0.5}, headers=h)
    assert r.json()["lessons"][lesson]["stars"] == round(3 * (len(in_lesson) - 1) / len(in_lesson))
    r = client.put(url, json={"learner": LEARNER, "section_id": in_lesson[-1]["id"], "score": 1}, headers=h)
    assert r.json()["lessons"][lesson]["stars"] == 3
    client.put(url, json={"learner": LEARNER, "section_id": in_lesson[0]["id"], "score": 0.2}, headers=h)  # a worse retry keeps the best score
    assert client.get(url, params={"learner": LEARNER}, headers=h).json()["completed"][in_lesson[0]["id"]] == 0.5
    assert client.get(url, params={"learner": "other-learner-1"}, headers=h).json()["completed"] == {}
    assert client.put(url, json={"learner": "bad id!", "section_id": secs[0]["id"]}, headers=h).status_code == 422
    assert client.put(url, json={"learner": LEARNER, "section_id": "nope"}, headers=h).status_code == 404
    assert client.put(url, json={"learner": LEARNER, "section_id": secs[0]["id"], "score": 3}, headers=h).status_code == 422


def test_regenerate_and_explain(app, client, tenant, fake):  # noqa: F811
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    secs = client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"]
    video = next(s for s in secs if s["kind"] == "video")
    stable = lambda s: {k: v for k, v in s.items() if k != "crop_url"}  # noqa: E731  (signed links rotate with time)
    others = {s["id"]: stable(s) for s in secs if s["id"] != video["id"]}
    r = client.post(f"/v1/documents/{doc_id}/sections/{video['id']}/regenerate", headers=h)
    assert r.status_code == 200 and r.json()["kind"] == "video" and r.json()["content"]["slides"]
    after = {s["id"]: stable(s) for s in client.get(f"/v1/documents/{doc_id}/sections", headers=h).json()["sections"] if s["id"] != video["id"]}
    assert after == others  # only the one section changed
    listen = next(s for s in secs if s["kind"] == "listen" and s["page"] == 16)
    e = client.post(f"/v1/documents/{doc_id}/sections/{listen['id']}/explain", headers=h).json()
    assert e["lang"] == "ar" and e["explanation"] and e["support"] == 1.0 and e["ai_generated"]


def test_learning_endpoints_are_tenant_isolated(app, client, tenant, fake):  # noqa: F811
    _, ha = tenant("alpha")
    _, hb = tenant("beta")
    doc_id, _ = ingest(app, client, ha)
    sid = client.get(f"/v1/documents/{doc_id}/sections", headers=ha).json()["sections"][0]["id"]
    assert client.get(f"/v1/documents/{doc_id}/sections", headers=hb).status_code == 404
    assert client.post(f"/v1/documents/{doc_id}/sections/{sid}/regenerate", headers=hb).status_code == 404
    assert client.post(f"/v1/documents/{doc_id}/sections/{sid}/explain", headers=hb).status_code == 404
    assert client.get(f"/v1/documents/{doc_id}/progress", params={"learner": LEARNER}, headers=hb).status_code == 404
    assert client.put(f"/v1/documents/{doc_id}/progress", json={"learner": LEARNER, "section_id": sid}, headers=hb).status_code == 404
    assert client.post(f"/v1/documents/{doc_id}/process", headers=hb).status_code == 404
