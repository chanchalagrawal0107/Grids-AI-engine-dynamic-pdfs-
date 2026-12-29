"""The studio job (Recording 2, steps ④-⑦): write -> verify -> plan -> voice -> render.

One shape for lesson videos, the book overview video and two-voice dialogues. Every step is idempotent and re-emits
its events from stored data (the replay UI depends on it). Scenes are voiced and rendered one by one; a failed scene
is marked and the others continue, so retrying it re-does only that scene (PDF-11/12).
"""
import json
import uuid

from ..documents.pipeline import _fatal, _is_fatal
from ..auth import TENANT_COLUMNS
from ..gateway.api import policy_of
from ..gateway.schemas import GatewayError, GenerateRequest
from ..jobs import JobContext, JobFailed
from ..learning.generate import support
from . import render as R, script as S, voice as V

STUDIO_STEPS = ["write", "verify", "plan", "voice", "render"]
ASPECT_KEY = {"16:9": "16x9", "9:16": "9x16", "1:1": "1x1"}


def queue(state, conn, media_id: str, tenant_id: str, document_id: str) -> str:
    job_id = state.jobs.create(conn, tenant_id, "studio", document_id)
    with conn:
        conn.execute("UPDATE media SET job_id = ?, status = 'queued', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (job_id, media_id))
    state.jobs.submit(job_id)
    return job_id


def ensure_media(state, conn, tenant_id: str, document_id: str, kind: str, scope_id: str | None, rng: tuple[int, int], lang: str | None = None) -> str:
    """The media item for (kind, scope, language), queued unless it is ready or already being made. Returns its id."""
    from collections import Counter

    langs = Counter(r[0] for r in conn.execute("SELECT lang FROM pages WHERE document_id = ? AND page_no BETWEEN ? AND ? AND lang IS NOT NULL", (document_id, *rng)))
    lang = lang or (langs.most_common(1)[0][0] if langs else "en")
    m = conn.execute("SELECT * FROM media WHERE document_id = ? AND kind = ? AND scope_id IS ? AND lang = ?", (document_id, kind, scope_id, lang)).fetchone()
    busy = m is not None and m["job_id"] is not None and conn.execute("SELECT 1 FROM jobs WHERE id = ? AND status IN ('queued', 'running')", (m["job_id"],)).fetchone()
    if m is not None and (m["status"] == "ready" or busy):
        return m["id"]
    media_id = m["id"] if m else str(uuid.uuid4())  # a failed item resumes from its last finished step
    if m is None:
        with conn:
            conn.execute("INSERT INTO media (id, tenant_id, document_id, kind, scope_id, lang) VALUES (?,?,?,?,?,?)", (media_id, tenant_id, document_id, kind, scope_id, lang))
    queue(state, conn, media_id, tenant_id, document_id)
    return media_id


def scope(conn, media) -> dict:
    """Pages, title and paragraphs the media is about: a lesson, a unit, or the whole book."""
    doc = conn.execute("SELECT * FROM documents WHERE id = ?", (media["document_id"],)).fetchone()
    if media["kind"] == "lesson_video":
        row = conn.execute("SELECT title, start_page, end_page FROM lessons WHERE id = ?", (media["scope_id"],)).fetchone()
    elif media["scope_id"]:
        row = conn.execute("SELECT title, start_page, end_page FROM units WHERE id = ?", (media["scope_id"],)).fetchone()
    else:
        row = {"title": doc["title"] or doc["filename"], "start_page": 1, "end_page": doc["page_count"]}
    if row is None:
        raise JobFailed("The lesson or unit no longer exists")
    rng = (doc["id"], row["start_page"], row["end_page"])
    pages = conn.execute("SELECT page_no, label, text, summary FROM pages WHERE document_id = ? AND page_no BETWEEN ? AND ? ORDER BY page_no", rng).fetchall()
    paragraphs = conn.execute("SELECT page_no, source_text FROM sections WHERE document_id = ? AND page_no BETWEEN ? AND ? AND reason IN ('read_aloud', 'key_term') "
                              "ORDER BY page_no, ord", rng).fetchall()
    lessons = conn.execute("SELECT title, start_page, end_page FROM lessons WHERE document_id = ? AND start_page BETWEEN ? AND ? ORDER BY start_page", rng).fetchall()
    units = [r[0] for r in conn.execute("SELECT title FROM units WHERE document_id = ? ORDER BY ord", (doc["id"],))]
    return {"doc": doc, "title": row["title"], "pages": pages, "paragraphs": paragraphs, "lessons": lessons, "units": units,
            "evidence": "\n".join(p["text"] for p in pages)}


def make_studio_handler(state):
    gateway, storage = state.gateway, state.storage

    def handler(ctx: JobContext) -> None:
        conn = ctx.conn()
        media_id = None
        try:
            media = conn.execute("SELECT * FROM media WHERE job_id = ?", (ctx.id,)).fetchone()
            tenant = conn.execute(f"SELECT {TENANT_COLUMNS} FROM tenants WHERE id = ?", (ctx.tenant_id,)).fetchone()
            if media is None or tenant is None:
                raise JobFailed("This video or dialogue no longer exists")
            media_id, policy = media["id"], policy_of(tenant)
            with conn:
                conn.execute("UPDATE media SET status = 'running', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (media_id,))
            sc = scope(conn, media)

            def ask(messages, schema, max_tokens):
                req = GenerateRequest(messages=messages, language=media["lang"], temperature=0.3, max_tokens=max_tokens)
                res = gateway.generate(req, policy, f"job:{ctx.id}:write", schema_model=schema)
                return res.data, {"generator": "llm", "model": res.model, "request_id": res.request_id, "ai_generated": True, "review": "unreviewed"}

            def speak(text, voice):
                return V.speak(gateway, storage, conn, policy, text, media["lang"], voice, f"job:{ctx.id}:voice")

            with ctx.step("write"):
                _write(ctx, conn, media_id, sc, ask)
            with ctx.step("verify"):
                _verify(ctx, conn, media_id, sc, ask)
            with ctx.step("plan"):
                _plan(ctx, conn, media_id, sc)
            with ctx.step("voice"):
                _voice(ctx, conn, media_id, speak)
            with ctx.step("render"):
                outputs = _render(ctx, conn, media_id, storage)
            with conn:
                conn.execute("UPDATE media SET status = 'ready', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (media_id,))
            ctx.emit("media_ready", {"kind": media["kind"], "duration_ms": outputs.get("duration_ms")}, step="render")
        except Exception:
            if media_id:
                with conn:
                    conn.execute("UPDATE media SET status = 'failed', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (media_id,))
            raise
        finally:
            conn.close()

    return handler


def _get(conn, media_id):
    return conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()


# ----------------------------------------------------------------------------- ④ write + verify


def _write(ctx, conn, media_id, sc, ask) -> None:
    media = _get(conn, media_id)
    if media["script"]:
        verify = json.loads(media["verify"] or "null")
        ctx.emit("step_skipped", {"reason": "already written"})
        ctx.emit("written", {"script": verify["draft"] if verify else json.loads(media["script"]), "generator": json.loads(media["meta"]).get("generator")})
        return
    lang, audience, title = media["lang"], sc["doc"]["audience"], sc["title"]
    try:
        if media["kind"] == "dialogue":
            draft, meta = ask(S.dialogue_messages(title, sc["pages"], lang, audience), S.DialogueOut, 1800)
        elif media["kind"] == "book_video":
            draft, meta = ask(S.book_messages(title, sc["units"], sc["pages"], lang, audience), S.LessonOut, 1500)
        else:
            draft, meta = ask(S.lesson_messages(title, sc["pages"], lang, audience), S.LessonOut, 1500)
    except GatewayError as e:
        if _is_fatal(e):
            raise _fatal(e)
        draft, meta = _fallback(media, sc), {"generator": "fallback", "llm_error": e.category.value}
    meta.update(prompt_version=S.PROMPT_VERSION, audience=audience)
    with conn:
        conn.execute("UPDATE media SET script = ?, meta = ?, title = ? WHERE id = ?", (S.dump(draft), S.dump(meta), draft.get("title") or title, media_id))
    ctx.emit("written", {"script": draft, "generator": meta["generator"]})


def _fallback(media, sc) -> dict:
    lang, title = media["lang"], sc["title"]
    texts = [p["source_text"] for p in sc["paragraphs"]] or [p["text"] for p in sc["pages"]]
    if media["kind"] != "dialogue":
        return S.fallback_lesson(title, texts, lang, book=media["kind"] == "book_video")
    topics = [(l["title"], next((p["source_text"] for p in sc["paragraphs"] if l["start_page"] <= p["page_no"] <= l["end_page"]), "")) for l in sc["lessons"]]
    return S.fallback_dialogue(title, [t for t in topics if t[1]] or [(title, " ".join(texts))], lang)


def _verify(ctx, conn, media_id, sc, ask) -> None:
    media = _get(conn, media_id)
    if media["verify"]:
        ctx.emit("step_skipped", {"reason": "already verified"})
    else:
        draft, meta = json.loads(media["script"]), json.loads(media["meta"])
        check = S.verify_dialogue if media["kind"] == "dialogue" else S.verify_lesson
        script, report = check(draft, sc["evidence"])
        if script is None:  # too little survived: use the book's own sentences instead
            script = _fallback(media, sc)
            report["fallback"] = True
            meta = {**meta, "generator": "fallback", "rejected": "failed verification"}
        if script.get("questions"):
            qs = script["questions"]
            try:
                agreed = S.agreed_questions(ask, qs, sc["pages"])
            except GatewayError as e:
                if _is_fatal(e):
                    raise _fatal(e)
                agreed = []  # unchecked questions are not shown to learners
            report["answer_check"] = {"checked": len(qs), "agreed": len(agreed)}
            script = {**script, "questions": agreed}
        with conn:
            conn.execute("UPDATE media SET script = ?, verify = ?, meta = ? WHERE id = ?", (S.dump(script), S.dump(report), S.dump(meta), media_id))
        media = _get(conn, media_id)
    report = json.loads(media["verify"])
    ctx.emit("verified", {"score": report["score"], "fallback": bool(report.get("fallback")), "script": json.loads(media["script"]),
                          **{k: report[k] for k in ("kept", "dropped", "dropped_turns", "flagged_turns", "answer_check") if k in report}})


# ----------------------------------------------------------------------------- scenes, voice, render


def _plan(ctx, conn, media_id, sc) -> None:
    media = _get(conn, media_id)
    if not conn.execute("SELECT 1 FROM media_scenes WHERE media_id = ?", (media_id,)).fetchone():
        script = json.loads(media["script"])
        if media["kind"] == "dialogue":
            scenes = S.plan_dialogue(script)
        else:
            figures = {r[0]: r[1] for r in conn.execute("SELECT page_no, id FROM sections WHERE document_id = ? AND reason = 'picture_needs_explaining' "
                                                         "ORDER BY page_no, ord DESC", (media["document_id"],))}

            def image_for(sentence: str) -> dict:
                best = max(sc["pages"], key=lambda p: support(sentence, p["text"]))
                return {"page": best["page_no"], "page_label": best["label"], "section_id": figures.get(best["page_no"])}

            subtitle = (sc["doc"]["title"] or "") if media["kind"] == "lesson_video" else R.TEXT[media["lang"]]["book"]
            scenes = S.plan_video(script, media["lang"], subtitle, image_for)
        with conn:
            conn.executemany("INSERT INTO media_scenes (media_id, n, tenant_id, kind, speaker, narration, data) VALUES (?,?,?,?,?,?,?)",
                             [(media_id, n, media["tenant_id"], s["kind"], s["speaker"], s["narration"], S.dump(s["data"])) for n, s in enumerate(scenes)])
    else:
        ctx.emit("step_skipped", {"reason": "already planned"})
    rows = conn.execute("SELECT n, kind, speaker, narration, data FROM media_scenes WHERE media_id = ? ORDER BY n", (media_id,)).fetchall()
    ctx.emit("planned", {"scenes": [{"n": r["n"], "kind": r["kind"], "speaker": r["speaker"], "narration": r["narration"], "data": json.loads(r["data"])} for r in rows]})


def _voice(ctx, conn, media_id, speak) -> None:
    rows = conn.execute("SELECT * FROM media_scenes WHERE media_id = ? ORDER BY n", (media_id,)).fetchall()
    failed = 0
    for r in rows:
        if r["audio_id"]:
            asset = conn.execute("SELECT duration_ms, marks, marks_estimated FROM audio_assets WHERE id = ?", (r["audio_id"],)).fetchone()
            asset = {"duration_ms": asset["duration_ms"], "marks": json.loads(asset["marks"]), "marks_estimated": bool(asset["marks_estimated"]), "cached": True}
        else:
            try:
                asset = speak(r["narration"], r["speaker"])
            except GatewayError as e:
                if _is_fatal(e):
                    raise _fatal(e)
                failed += 1
                with conn:
                    conn.execute("UPDATE media_scenes SET status = 'failed', error = ? WHERE media_id = ? AND n = ?", (f"voice: {e.category.value}", media_id, r["n"]))
                ctx.emit("scene_failed", {"n": r["n"], "stage": "voice", "error": e.category.value})
                continue
            with conn:
                conn.execute("UPDATE media_scenes SET audio_id = ?, error = NULL WHERE media_id = ? AND n = ?", (asset["id"], media_id, r["n"]))
        ctx.emit("scene_voiced", {"n": r["n"], "of": len(rows), "speaker": r["speaker"], "narration": r["narration"], "duration_ms": asset["duration_ms"],
                                  "words": len(asset["marks"]), "marks_estimated": asset["marks_estimated"], "cached": asset["cached"]})
    if failed:
        raise JobFailed(f"{failed} scene(s) could not be voiced; retry them")


def _scenes_with_audio(conn, storage, media):
    out = []
    for r in conn.execute("SELECT s.*, a.format, a.duration_ms, a.marks FROM media_scenes s JOIN audio_assets a ON a.id = s.audio_id "
                          "WHERE s.media_id = ? ORDER BY s.n", (media["id"],)):
        data = json.loads(r["data"])
        if r["kind"] == "image":  # resolve the book image now: stored data keeps only its provenance (page, section)
            data["image_path"] = str(storage.section_image(media["tenant_id"], media["document_id"], data["section_id"]) if data.get("section_id")
                                     else storage.page_image(media["tenant_id"], media["document_id"], data["page"], "page"))
        out.append({"n": r["n"], "kind": r["kind"], "speaker": r["speaker"], "narration": r["narration"], "data": data, "duration_ms": r["duration_ms"],
                    "marks": json.loads(r["marks"]), "audio": storage.audio_file(media["tenant_id"], r["audio_id"], r["format"])})
    return out


def _render(ctx, conn, media_id, storage) -> dict:
    media = _get(conn, media_id)
    out_dir = storage.media_dir(media["tenant_id"], media["document_id"], media_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    scenes = _scenes_with_audio(conn, storage, media)
    outputs = json.loads(media["outputs"])
    if media["kind"] == "dialogue":
        mp3 = out_dir / "dialogue.mp3"
        if not mp3.exists() or "audio" not in outputs:
            outputs["audio"] = {"file": mp3.name, "peaks": R.mix_dialogue([s["audio"] for s in scenes], mp3)}
        else:
            ctx.emit("step_skipped", {"reason": "already mixed"})
        t, turns = 0, []
        for s in scenes:
            turns.append({"n": s["n"], "start_ms": t, "end_ms": t + s["duration_ms"]})
            t += s["duration_ms"] + R.GAP_MS
        outputs.update(turns=turns, duration_ms=t)
        with conn:
            conn.execute("UPDATE media_scenes SET status = 'ready' WHERE media_id = ?", (media_id,))
    else:
        meta = {"lang": media["lang"], "title": media["title"]}
        failed: set[int] = set()
        lengths = {s["n"]: -(-(s["duration_ms"] + R.TAIL_MS) * R.FPS // 1000) * 1000 // R.FPS for s in scenes}  # frame-rounded, as encoded
        for aspect in json.loads(media["aspects"]):
            seg_dir = out_dir / ASPECT_KEY[aspect]
            seg_dir.mkdir(exist_ok=True)
            final = out_dir / f"video-{ASPECT_KEY[aspect]}.mp4"
            for s in scenes:
                seg = seg_dir / f"scene-{s['n']:02d}.mp4"
                if seg.exists():
                    continue
                final.unlink(missing_ok=True)
                try:
                    R.render_scene(s, meta, s["audio"], s["marks"], s["duration_ms"], aspect, seg)
                except Exception as e:  # one broken scene must not stop the others
                    seg.unlink(missing_ok=True)
                    failed.add(s["n"])
                    with conn:
                        conn.execute("UPDATE media_scenes SET status = 'failed', error = ? WHERE media_id = ? AND n = ?",
                                     (f"render: {type(e).__name__}: {str(e)[:160]}", media_id, s["n"]))
                    ctx.emit("scene_failed", {"n": s["n"], "stage": "render", "aspect": aspect, "error": type(e).__name__})
                    continue
                ctx.emit("scene_rendered", {"n": s["n"], "kind": s["kind"], "aspect": aspect, "duration_ms": lengths[s["n"]]})
            if failed:
                continue
            if not final.exists():
                R.concat([seg_dir / f"scene-{s['n']:02d}.mp4" for s in scenes], final)
            outputs.setdefault("videos", {})[aspect] = {"file": final.name, "duration_ms": sum(lengths.values())}
        if failed:
            raise JobFailed(f"{len(failed)} scene(s) failed to render; retry them")
        offsets, t = {}, 0
        for s in scenes:
            offsets[s["n"]], t = t, t + lengths[s["n"]]
        cues = R.caption_cues([(offsets[s["n"]], s["narration"], s["marks"]) for s in scenes])
        for name, text in (("captions.srt", R.srt(cues)), ("captions.vtt", R.vtt(cues))):
            (out_dir / name).write_text(text, encoding="utf-8", newline="\n")  # same bytes on every OS
        outputs.update(captions={"srt": "captions.srt", "vtt": "captions.vtt"}, duration_ms=t,
                       scenes=[{"n": s["n"], "start_ms": offsets[s["n"]], "end_ms": offsets[s["n"]] + lengths[s["n"]]} for s in scenes])
        with conn:
            conn.execute("UPDATE media_scenes SET status = 'ready', error = NULL WHERE media_id = ?", (media_id,))
    with conn:
        conn.execute("UPDATE media SET outputs = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (S.dump(outputs), media_id))
    return outputs
