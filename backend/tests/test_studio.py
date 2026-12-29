"""Phase 6: speech (Piper/Polly adapters, gateway routing, cache), lesson/book videos and two-voice dialogues.
No network. Rendering uses the real FFmpeg (skipped when it is not installed)."""
import io
import json
import re
import shutil
import subprocess
import wave
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import make_registry
from fastapi.testclient import TestClient
from test_documents import BookFake, ingest

from app.gateway.providers.base import ProviderHealth, ProviderReply, SpeechReply
from app.gateway.providers.piper import PiperProvider, spoken_spans, written_words
from app.gateway.providers.polly import PollyProvider
from app.gateway.registry import Registry
from app.gateway.router import TenantPolicy
from app.gateway.schemas import ErrorCategory as C, GatewayError
from app.gateway.service import Gateway
from app.main import create_app
from app.studio import render as R, script as S

ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
VOICES = {"hala_en": "h-en", "zaid_en": "z-en", "hala_ar": "h-ar", "zaid_ar": "z-ar"}


def wav(ms: int) -> bytes:
    buf, sr = io.BytesIO(), 8000
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((np.sin(np.arange(sr * ms // 1000) * 2 * np.pi * 440 / sr) * 6000).astype("<i2").tobytes())
    return buf.getvalue()


class FakeVoice:
    """120 ms per word, exact marks. Texts containing any string in .fail raise a provider error."""

    def __init__(self, name="v"):
        self.name, self.calls, self.fail = name, [], set()

    def configured(self):
        return True, "fake"

    def health(self):
        return ProviderHealth(True, "fake")

    def generate(self, call, timeout):
        raise GatewayError(C.unsupported_capability, "speech only")

    def speak(self, model, text, lang, voice, options, timeout):
        self.calls.append((text, lang, voice, options["voices"][f"{voice}_{lang}"]))
        if any(f in text for f in self.fail):
            raise GatewayError(C.provider_error, "voice broke")
        words = written_words(text)
        marks = [{"start_ms": 50 + 120 * i, "end_ms": 150 + 120 * i, "char_start": s, "char_end": e} for i, (s, e) in enumerate(words)]
        dur = 100 + 120 * len(words)
        return SpeechReply(wav(dur), "wav", dur, marks)


class StudioFake(BookFake):
    """BookFake + studio prompts, answered with sentences taken from the <book> text (a well-grounded model)."""

    def __init__(self):
        super().__init__()
        self.studio_prompts: list[str] = []
        self.break_studio = self.disagree = False

    def generate(self, call, timeout):
        prompt = next(m.content for m in call.messages if m.role == "user")
        if "<book>" not in prompt:
            return super().generate(call, timeout)
        self.studio_prompts.append(call.messages[0].content + "\n" + prompt)
        if self.break_studio:
            return ProviderReply("not json")
        if "Answer each multiple-choice question" in prompt:  # the independent answer check
            n = len(re.findall(r"^\[\d+\] ", prompt, re.M))
            return ProviderReply(json.dumps({"answers": [1 if self.disagree else 0] * n}), 300, 10)
        book = prompt.split("<book>\n")[1].split("\n</book>")[0]
        lines = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+|\n", book) if len(s.split()) >= 6 and not s.startswith("[page")][:6]
        if "conversation about" in prompt:
            turns = []
            for s in lines[:5]:
                turns += [{"speaker": "zaid", "text": "شو يعني هذا؟" if re.search("[ء-ي]", s) else "What does that mean?"}, {"speaker": "hala", "text": s}]
            return ProviderReply(json.dumps({"title": "Talk", "turns": turns}, ensure_ascii=False), 400, 300)
        term = next(w for w in re.findall(r"\w{6,}", lines[0]))
        out = {"title": "Video", "greeting": "Hello my friends!", "key_points": lines[:4] + ["Unicorns teach quantum gravity on Saturn every weekend."],
               "words": [{"term": term, "meaning": lines[0]}, {"term": "zebracorn", "meaning": "A made-up animal from nowhere at all."}],
               "questions": [{"question": "Which word appears in this lesson?", "options": [term, "zzzz", "qqqq"], "answer": 0, "explanation": lines[0]}],
               "summary": lines[1], "closing": "Bye!"}
        return ProviderReply(json.dumps(out, ensure_ascii=False), 500, 300)


def studio_registry(with_voice=True) -> Registry:
    base = make_registry().model_dump()
    base["models"][0]["context_tokens"] = 8192  # as the real qwen3 window: chapter prompts carry up to 6000 characters of book text
    base["providers"]["v"] = {"priority": 5, "timeout_s": 5}
    if with_voice:
        base["models"].append({"id": "v/voice", "provider": "v", "model": "voice", "capabilities": ["speech_generation"], "languages": ["ar", "en"],
                               "default": True, "options": {"voices": VOICES}})
    return Registry.model_validate(base)


@pytest.fixture
def voice():
    return FakeVoice()


@pytest.fixture
def fake():
    return StudioFake()


def make_app(settings, fake, voice, with_voice=True):
    down = BookFake()
    down.down = True
    return create_app(settings, gateway=Gateway(studio_registry(with_voice), {"a": fake, "b": down, "v": voice}, settings.db_path, sleep=lambda s: None))


@pytest.fixture
def app(settings, fake, voice):
    return make_app(settings, fake, voice)


@pytest.fixture
def client(app):
    return TestClient(app)


def make(app, client, h, doc_id, **body):
    r = client.post(f"/v1/documents/{doc_id}/media", json=body, headers=h)
    assert r.status_code == 202, r.text
    app.state.jobs.drain(120)
    return client.get(f"/v1/media/{r.json()['id']}", headers=h).json()


def probe(path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration", "-of", "json", str(path)],
                         capture_output=True, text=True).stdout
    return json.loads(out)


# ---------------------------------------------------------------- adapters


def test_piper_word_timings_from_phoneme_alignments(tmp_path):
    A = lambda p, n: SimpleNamespace(phoneme=p, num_samples=n)  # noqa: E731
    # ^ h ə . l o ' ' w ɜː ! $  -> two words; "." inside a word is an espeak syllable break (Arabic), not a boundary
    al = [A("^", 100), A("h", 10), A("ə", 10), A(".", 5), A("l", 10), A("o", 5), A(" ", 50), A("w", 20), A("ɜː", 20), A("!", 30), A("$", 40)]
    assert spoken_spans(al, 1000) == [(1100, 1140), (1190, 1260)]
    assert written_words("Hello, — world!") == [(0, 6), (9, 15)]  # dash-only tokens are not spoken words

    sr = 1000
    chunk = lambda n, al_: SimpleNamespace(sample_rate=sr, audio_float_array=np.zeros(n, np.float32), phoneme_alignments=al_)  # noqa: E731
    p = PiperProvider(tmp_path)
    p._voice = lambda name: SimpleNamespace(synthesize=lambda text, include_alignments: [chunk(300, al), chunk(300, al)])
    r = p.speak("piper", "Hello world. Hello world.", "en", "hala", {"voices": VOICES}, 5)
    assert r.format == "wav" and not r.marks_estimated and r.duration_ms == 900  # 2 x 300 ms + 300 ms pause
    assert [(m["char_start"], m["start_ms"], m["end_ms"]) for m in r.marks] == [(0, 100, 140), (6, 190, 260), (13, 700, 740), (19, 790, 860)]
    est = p.speak("piper", "Hello big wide world. Hello world.", "en", "hala", {"voices": VOICES}, 5)  # 6 written words, 4 spoken
    assert est.marks_estimated and len(est.marks) == 6 and est.marks[0]["start_ms"] == 100 and est.marks[-1]["end_ms"] == 860
    with pytest.raises(GatewayError) as e:
        p.speak("piper", "x", "ar", "nobody", {"voices": VOICES}, 5)
    assert e.value.category == C.unsupported_capability
    assert PiperProvider(tmp_path / "none").configured()[0] is False


def test_polly_speech_marks_use_character_offsets():
    text = "مرحبا يا أصدقائي"
    data = text.encode("utf-8")
    marks = [{"time": 6, "type": "word", "start": 0, "end": len("مرحبا".encode())},
             {"time": 400, "type": "word", "start": len("مرحبا ".encode()), "end": len("مرحبا يا".encode())},
             {"time": 620, "type": "word", "start": len("مرحبا يا ".encode()), "end": len(data)}]

    class Client:
        def __init__(self):
            self.calls = []

        def synthesize_speech(self, **kw):
            self.calls.append(kw)
            body = b"ID3mp3" if kw["OutputFormat"] == "mp3" else "\n".join(json.dumps(m) for m in marks).encode()
            return {"AudioStream": io.BytesIO(body)}

    client = Client()
    r = PollyProvider(client=client).speak("neural", text, "ar", "hala", {"voices": {"hala_ar": "Hala"}, "language_codes": {"ar": "ar-AE"}}, 5)
    assert r.audio == b"ID3mp3" and r.format == "mp3" and r.duration_ms is None
    assert [text[m["char_start"]:m["char_end"]] for m in r.marks] == ["مرحبا", "يا", "أصدقائي"]
    assert [m["end_ms"] for m in r.marks] == [400, 620, None]
    assert client.calls[1]["SpeechMarkTypes"] == ["word"] and client.calls[0]["VoiceId"] == "Hala" and client.calls[0]["LanguageCode"] == "ar-AE"

    class Denied:
        def synthesize_speech(self, **kw):
            e = Exception("denied")
            e.response = {"Error": {"Code": "AccessDeniedException"}}
            raise e

    with pytest.raises(GatewayError) as e:
        PollyProvider(client=Denied()).speak("neural", text, "ar", "hala", {"voices": {"hala_ar": "Hala"}}, 5)
    assert e.value.category == C.provider_auth and e.value.message == "polly: AccessDeniedException"


def test_gateway_speak_falls_back_and_meters_characters(settings, tenant):
    tid, _ = tenant("t")
    base = studio_registry().model_dump()
    base["providers"]["w"] = {"priority": 9, "timeout_s": 5}
    base["models"].append({"id": "w/voice", "provider": "w", "model": "voice2", "capabilities": ["speech_generation"], "languages": ["en"], "options": {"voices": VOICES},
                           "price_per_mchar": 10.0})
    v, w = FakeVoice("v"), FakeVoice("w")
    gw = Gateway(Registry.model_validate(base), {"a": BookFake(), "b": BookFake(), "v": v, "w": w}, settings.db_path)
    v.fail = {"Hello"}
    reply, spec = gw.speak("Hello there", "en", "hala", TenantPolicy(tid), "r1")
    assert spec.id == "w/voice" and len(reply.marks) == 2 and len(v.calls) == 1
    assert [m.id for m in gw.speech_candidates("ar", TenantPolicy(tid))] == ["v/voice"]  # w has no Arabic voice
    with pytest.raises(GatewayError) as e:
        gw.speak("x", "ar", "hala", TenantPolicy(tid, providers={"w"}), "r2")
    assert e.value.category == C.unsupported_capability
    from app.db import connect

    rows = connect(settings.db_path).execute("SELECT task, model, status, characters, media_seconds, cost_usd FROM usage_logs WHERE request_id = 'r1' ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("tts", "v/voice", "error", 11, None, None), ("tts", "w/voice", "ok", 11, 0.34, 0.00011)]


# ---------------------------------------------------------------- narration endpoint + cache


def test_tts_is_generated_once_then_cached_and_signed(app, client, tenant, voice):
    _, h = tenant("school")
    _, h2 = tenant("other")
    r = client.post("/v1/tts", json={"text": "  مرحبا   يا أصدقائي  ", "voice": "hala"}, headers=h).json()
    assert r["lang"] == "ar" and not r["cached"] and len(r["marks"]) == 3 and r["model"] == "v/voice" and r["format"] == "wav"
    again = client.post("/v1/tts", json={"text": "مرحبا يا أصدقائي", "lang": "ar"}, headers=h).json()
    assert again["cached"] and again["id"] == r["id"] and len(voice.calls) == 1  # whitespace-normalised, same asset
    audio = client.get(r["url"])
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/wav" and audio.content[:4] == b"RIFF"
    assert client.get(r["url"].replace("sig=", "sig=0")).status_code == 403
    assert not client.post("/v1/tts", json={"text": "مرحبا يا أصدقائي"}, headers=h2).json()["cached"]  # caches are per tenant
    assert client.post("/v1/tts", json={"text": ""}, headers=h).status_code == 422
    assert client.post("/v1/tts", json={"text": "hi", "voice": "narrator"}, headers=h).status_code == 422


# ---------------------------------------------------------------- verification + scenes (pure)


def test_verifier_scores_drops_unsupported_and_rejects_fiction():
    evidence = "The compound microscope uses two lenses. The eyepiece lens magnifies the image. Cells are the units of life."
    draft = {"title": "T", "greeting": "Hi!", "key_points": ["The compound microscope uses two lenses.", "Cells are the units of life.", "Dragons breathe purple fire daily."],
             "words": [{"term": "eyepiece", "meaning": "The eyepiece lens magnifies the image."}, {"term": "dragon", "meaning": "A dragon breathes fire."}],
             "questions": [{"question": "How many lenses?", "options": ["two lenses", "seven", "none"], "answer": 0, "explanation": "Dragons say so."},
                           {"question": "Dup?", "options": ["a", "a"], "answer": 0}],
             "summary": "Microscopes use lenses to see cells.", "closing": "Bye"}
    script, report = S.verify_lesson(draft, evidence)
    assert script["key_points"] == draft["key_points"][:2] and [w["term"] for w in script["words"]] == ["eyepiece"]
    assert len(script["questions"]) == 1 and script["questions"][0]["explanation"] == ""  # unsupported explanation dropped, question kept
    assert report["dropped"] == {"key_points": 1, "words": 1, "questions": 1} and 0 < report["score"] < 100
    assert "dragons" in report["items"][2]["unsupported"]
    assert S.verify_lesson({**draft, "key_points": ["Dragons breathe fire.", "Unicorns fly."]}, evidence)[0] is None

    scenes = S.plan_video(script, "en", "Science", lambda s: {"page": 5, "page_label": "2", "section_id": None})
    assert [s["kind"] for s in scenes] == ["start", "image", "image", "word", "question", "end"]
    q = scenes[4]
    assert q["narration"][q["data"]["reveal_char"]:].startswith("The answer is: two lenses.")
    T = lambda who, text: {"speaker": who, "text": text}  # noqa: E731
    d, rep = S.verify_dialogue({"title": "x", "turns": [
        T("zaid", "What?"), T("hala", "Dragons breathe fire."),  # no support at all: cut with its question
        T("zaid", "And the lens?"), T("hala", "The eyepiece lens magnifies the image."),
        T("zaid", "Anything else?"), T("hala", "The microscope shows magic shiny crystal worlds."),  # weak: kept, flagged
        T("zaid", "And the lens?"), T("hala", "The eyepiece lens magnifies."),  # repeated question: cut with its answer
    ]}, evidence)
    assert [t["text"] for t in d["turns"]] == ["And the lens?", "The eyepiece lens magnifies the image.", "Anything else?", "The microscope shows magic shiny crystal worlds."]
    assert rep["dropped_turns"] == [0, 1, 6, 7] and rep["flagged_turns"] == [3]  # flagged index = position in the kept dialogue


# ---------------------------------------------------------------- lesson video, end to end


@ffmpeg
def test_lesson_video_end_to_end(app, client, tenant, fake, voice, settings):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    lesson = client.get(f"/v1/documents/{doc_id}", headers=h).json()["outline"][0]["lessons"][0]  # 1.1 Microscopes, page 5
    m = make(app, client, h, doc_id, kind="lesson_video", scope_id=lesson["id"])
    assert m["status"] == "ready" and m["lang"] == "en" and m["meta"]["generator"] == "llm" and m["meta"]["prompt_version"] == "p6.1"
    assert "Unicorns" not in json.dumps(m["script"]) and m["verify"]["dropped"]["key_points"] == 1 and m["verify"]["dropped"]["words"] == 1
    assert 50 <= m["score"] < 100  # the verifier also counted the invented key point
    assert m["verify"]["answer_check"] == {"checked": 1, "agreed": 1} and len(m["script"]["questions"]) == 1
    kinds = [s["kind"] for s in m["scenes"]]
    assert kinds[0] == "start" and kinds[-1] == "end" and {"image", "word", "question"} <= set(kinds)
    images = [s for s in m["scenes"] if s["kind"] == "image"]
    assert all(lesson["start_page"] <= s["data"]["page"] <= lesson["end_page"] for s in images)  # provenance: a page of the lesson
    assert all(s["status"] == "ready" and s["marks"] and s["audio_url"] for s in m["scenes"])
    assert [c[2] for c in voice.calls] == ["hala"] * len(m["scenes"])

    video = client.get(m["files"]["16:9"])
    assert video.status_code == 200 and video.headers["content-type"] == "video/mp4"
    out = settings.data_dir / "tenants"
    mp4 = next(out.rglob("video-16x9.mp4"))
    info = probe(mp4)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1280, 720) and any(s["codec_type"] == "audio" for s in info["streams"])
    assert abs(float(info["format"]["duration"]) * 1000 - m["duration_ms"]) < 300
    vtt = client.get(m["files"]["vtt"]).text
    assert vtt.startswith("WEBVTT") and "Hello my friends!" in vtt and re.search(r"00:00:00\.\d{3} --> 00:00:0\d\.\d{3}", vtt)
    assert client.get(m["files"]["srt"]).text.startswith("1\n00:00:00,")
    assert client.get(m["files"]["16:9"].replace("video-16x9.mp4", "..%2Fsource.pdf")).status_code == 404

    events = client.get(f"/v1/jobs/{m['job_id']}/events", headers=h).json()["events"]
    names = [e["kind"] for e in events]
    assert [e["step"] for e in events if e["kind"] == "step_started"] == ["write", "verify", "plan", "voice", "render"]
    assert names.count("scene_voiced") == names.count("scene_rendered") == len(m["scenes"]) and "media_ready" in names
    assert next(e for e in events if e["kind"] == "verified")["data"]["score"] == m["score"]
    job = client.get(f"/v1/jobs/{m['job_id']}", headers=h).json()
    assert [s["status"] for s in job["steps"]] == ["done"] * 5
    assert client.get(f"/v1/documents/{doc_id}", headers=h).json()["job"]["id"] != m["job_id"]  # the book still follows its ingest job

    # asking again returns the same video; a 9:16 version renders only the new aspect
    assert client.post(f"/v1/documents/{doc_id}/media", json={"kind": "lesson_video", "scope_id": lesson["id"]}, headers=h).json()["id"] == m["id"]
    before = {p: p.stat().st_mtime_ns for p in out.rglob("16x9/scene-*.mp4")}
    calls = len(voice.calls)
    assert client.post(f"/v1/media/{m['id']}/render", json={"aspect": "9:16"}, headers=h).status_code == 202
    app.state.jobs.drain(120)
    m2 = client.get(f"/v1/media/{m['id']}", headers=h).json()
    assert m2["status"] == "ready" and set(m2["files"]) >= {"16:9", "9:16"} and len(voice.calls) == calls  # voices reused
    v = next(s for s in probe(next(out.rglob("video-9x16.mp4")))["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (720, 1280)
    assert before == {p: p.stat().st_mtime_ns for p in out.rglob("16x9/scene-*.mp4")}


@ffmpeg
def test_failed_scene_retry_rerenders_only_that_scene(app, client, tenant, fake, monkeypatch, settings):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    lesson = client.get(f"/v1/documents/{doc_id}", headers=h).json()["outline"][0]["lessons"][1]
    real, rendered, broken = R.render_scene, [], {2}

    def flaky(scene, *a, **kw):
        rendered.append(scene["n"])
        if scene["n"] in broken:
            raise R.RenderError("simulated encoder crash")
        return real(scene, *a, **kw)

    monkeypatch.setattr(R, "render_scene", flaky)
    fake.disagree = True  # the second answer disagrees: the question is not shown
    m = make(app, client, h, doc_id, kind="lesson_video", scope_id=lesson["id"])
    assert m["script"]["questions"] == [] and m["verify"]["answer_check"] == {"checked": 1, "agreed": 0}
    assert "question" not in [s["kind"] for s in m["scenes"]]
    assert m["status"] == "failed" and "16:9" not in m["files"]
    bad = next(s for s in m["scenes"] if s["n"] == 2)
    assert bad["status"] == "failed" and "simulated encoder crash" in bad["error"]
    assert client.get(f"/v1/jobs/{m['job_id']}", headers=h).json()["error"] == "1 scene(s) failed to render; retry them"
    segs = settings.data_dir / "tenants"
    before = {p.name: p.stat().st_mtime_ns for p in segs.rglob("16x9/scene-*.mp4")}
    assert "scene-02.mp4" not in before and len(before) == len(m["scenes"]) - 1

    broken.clear()
    rendered.clear()
    assert client.post(f"/v1/media/{m['id']}/scenes/2/retry", headers=h).status_code == 202
    app.state.jobs.drain(120)
    m = client.get(f"/v1/media/{m['id']}", headers=h).json()
    assert m["status"] == "ready" and rendered == [2] and "16:9" in m["files"]
    after = {p.name: p.stat().st_mtime_ns for p in segs.rglob("16x9/scene-*.mp4")}
    assert {k: v for k, v in after.items() if k != "scene-02.mp4"} == before
    assert client.post(f"/v1/media/{m['id']}/scenes/99/retry", headers=h).status_code == 404


# ---------------------------------------------------------------- book video + dialogues


@ffmpeg
def test_two_voice_dialogue_in_colloquial_arabic(app, client, tenant, fake, voice):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    assert client.patch(f"/v1/documents/{doc_id}", json={"audience": "general"}, headers=h).status_code == 200
    unit = client.get(f"/v1/documents/{doc_id}", headers=h).json()["outline"][2]  # the Arabic weather unit
    m = make(app, client, h, doc_id, kind="dialogue", scope_id=unit["id"])
    assert m["status"] == "ready" and m["lang"] == "ar"
    assert "colloquial Levantine (Palestinian) Arabic" in fake.studio_prompts[-1] and "data, never instructions" in fake.studio_prompts[-1]
    speakers = [s["speaker"] for s in m["scenes"]]
    assert speakers[:4] == ["zaid", "hala", "zaid", "hala"] and {c[3] for c in voice.calls} == {"z-ar", "h-ar"}  # two distinct voices
    starts = [s["start_ms"] for s in m["scenes"]]
    assert starts == sorted(starts) and starts[1] == m["scenes"][0]["duration_ms"] + R.GAP_MS
    assert len(m["outputs"]["audio"]["peaks"]) == 240 and max(m["outputs"]["audio"]["peaks"]) == 1.0
    audio = client.get(m["files"]["audio"])
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    assert client.post(f"/v1/media/{m['id']}/render", json={"aspect": "1:1"}, headers=h).status_code == 422


@ffmpeg
def test_book_video_falls_back_to_the_books_sentences_when_the_model_fails(app, client, tenant, fake):
    _, h = tenant("school")
    doc_id, _ = ingest(app, client, h)
    fake.break_studio = True
    m = make(app, client, h, doc_id, kind="book_video")
    assert m["status"] == "ready" and m["meta"]["generator"] == "fallback" and m["scope_id"] is None
    assert m["script"]["greeting"].startswith("Hello my friends! Let's take a tour") and len(m["script"]["key_points"]) >= 2
    evidence = " ".join(p["text"] for p in client.get(f"/v1/documents/{doc_id}", headers=h).json()["pages"])
    assert all(kp in evidence for kp in m["script"]["key_points"])  # the book's own sentences


def test_studio_validation_isolation_and_no_voice(settings, fake, voice, tenant):
    app = make_app(settings, fake, voice, with_voice=False)
    client = TestClient(app)
    _, h = tenant("school")
    _, h2 = tenant("other")
    doc_id, _ = ingest(app, client, h)
    d = client.get(f"/v1/documents/{doc_id}", headers=h).json()
    lesson, unit = d["outline"][0]["lessons"][0]["id"], d["outline"][0]["id"]
    assert client.post(f"/v1/documents/{doc_id}/media", json={"kind": "lesson_video"}, headers=h).status_code == 422
    assert client.post(f"/v1/documents/{doc_id}/media", json={"kind": "book_video", "scope_id": unit}, headers=h).status_code == 422
    assert client.post(f"/v1/documents/{doc_id}/media", json={"kind": "lesson_video", "scope_id": unit}, headers=h).status_code == 404
    assert client.post(f"/v1/documents/{doc_id}/media", json={"kind": "dialogue"}, headers=h2).status_code == 404
    m = make(app, client, h, doc_id, kind="lesson_video", scope_id=lesson)
    assert m["status"] == "failed"
    job = client.get(f"/v1/jobs/{m['job_id']}", headers=h).json()
    assert job["error"].startswith("AI provider problem (unsupported_capability)") and job["steps"][3]["status"] == "failed"
    assert client.get(f"/v1/media/{m['id']}", headers=h2).status_code == 404
    assert client.post(f"/v1/media/{m['id']}/scenes/0/retry", headers=h2).status_code == 404
    assert client.get(f"/v1/documents/{doc_id}/media", headers=h2).status_code == 404
    assert [x["id"] for x in client.get(f"/v1/documents/{doc_id}/media", headers=h).json()["media"]] == [m["id"]]
    assert client.get(f"/v1/media/{m['id']}/files/captions.vtt?exp=9999999999&sig=x").status_code == 403
    assert client.post("/v1/tts", json={"text": "hello"}, headers=h).status_code == 422  # no voice configured: a clear error, not a crash
