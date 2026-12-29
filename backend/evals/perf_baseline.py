"""Performance baseline (Phase 9). Writes evals/reports/perf-<time>.{json,md}.

  python evals/perf_baseline.py           API latency with deterministic fake models (no GPU): ingest time, p50/p95 per endpoint
  python evals/perf_baseline.py --live    plus tutor time-to-first-token on the real local model (PDF-16 target: p95 <= 3 s),
                                          against the documents already processed in DATA_DIR
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1] / "tests"), str(HERE.parents[1])]
LIVE = "--live" in sys.argv
LIVE_DATA = os.environ.get("DATA_DIR")


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 1)


def timed(fn, n: int = 30) -> dict:
    ms = []
    for _ in range(n):
        t = time.perf_counter()
        r = fn()
        ms.append((time.perf_counter() - t) * 1000)
        assert r.status_code == 200, (r.status_code, r.text[:200])
    return {"n": n, "p50_ms": pct(ms, 50), "p95_ms": pct(ms, 95), "max_ms": round(max(ms), 1)}


def fake_baseline() -> dict:
    os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="grids-perf-")
    from fastapi.testclient import TestClient

    from app.auth import create_tenant
    from app.config import Settings
    from app.db import connect, migrate
    from test_documents import BOOK
    from test_matn import MatnFake
    from test_studio import FakeVoice, make_app

    os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="grids-perf-")  # importing the test helpers loaded conftest's temp dir: use our own
    s = Settings()
    app = make_app(s, MatnFake(), FakeVoice())
    conn = connect(s.db_path)
    migrate(conn)
    _, key = create_tenant(conn, "perf")
    c, h = TestClient(app), {"Authorization": f"Bearer {key}"}
    t = time.perf_counter()
    doc = c.post("/v1/documents", files={"file": ("b.pdf", BOOK.read_bytes(), "application/pdf")}, data={"outputs": "activities,knowledge"}, headers=h).json()["document"]["id"]
    app.state.jobs.drain(600)
    ingest_s = round(time.perf_counter() - t, 1)
    unit = c.get(f"/v1/documents/{doc}", headers=h).json()["outline"][0]["id"]
    endpoints = {
        "GET /v1/documents/{id}": lambda: c.get(f"/v1/documents/{doc}", headers=h),
        "GET /v1/documents/{id}/sections": lambda: c.get(f"/v1/documents/{doc}/sections", headers=h),
        "GET /v1/documents/{id}/search": lambda: c.get(f"/v1/documents/{doc}/search", params={"q": "magnification"}, headers=h),
        "GET /v1/documents/{id}/knowledge": lambda: c.get(f"/v1/documents/{doc}/knowledge", headers=h),
        "GET .../knowledge/articles/{unit}": lambda: c.get(f"/v1/documents/{doc}/knowledge/articles/{unit}", headers=h),
        "GET .../knowledge/mindmap": lambda: c.get(f"/v1/documents/{doc}/knowledge/mindmap", headers=h),
        "GET .../practice/round": lambda: c.get(f"/v1/documents/{doc}/practice/round", params={"learner": "l-perf-learner"}, headers=h),
        "GET .../review": lambda: c.get(f"/v1/documents/{doc}/review", headers=h),
        "POST /v1/tts (cache hit)": lambda: c.post("/v1/tts", json={"text": "Hello my friends, welcome to the lesson."}, headers=h),
    }
    c.post("/v1/tts", json={"text": "Hello my friends, welcome to the lesson."}, headers=h)  # warm the narration cache
    exports = {}
    files = {f["name"]: f["url"] for f in c.get(f"/v1/documents/{doc}/exports", headers=h).json()["files"]}
    for name in ("document.md", "document.json", "annotated.pdf", "images.zip", "site.zip"):
        t = time.perf_counter()
        r = c.get(files[name])
        exports[name] = {"ms": round((time.perf_counter() - t) * 1000), "bytes": len(r.content)}
    return {"ingest_with_activities_and_knowledge_s (fake models, 20 pages)": ingest_s, "endpoints": {k: timed(fn) for k, fn in endpoints.items()}, "exports": exports}


def live_first_token() -> dict:
    os.environ["DATA_DIR"] = LIVE_DATA or "data"
    os.environ["GATEWAY_WARMUP"] = "1"  # the fake-model part loaded the test helpers, which switch warm-up off
    from fastapi.testclient import TestClient

    from app.auth import current_tenant
    from app.db import connect
    from app.main import create_app

    t = time.perf_counter()
    app = create_app()
    if app.state.warmup:  # measure as a user would see it after the server has started and warmed up
        app.state.warmup.join(900)
    warm_s = round(time.perf_counter() - t, 1)
    conn = connect(app.state.settings.db_path)
    questions = {"science-and-life-part-1.pdf": ["What does the objective lens do?", "What is kinetic energy?", "ما الأداة التي تقيس سرعة الرياح؟",
                                                 "How do cells divide?", "Who painted the Mona Lisa?"],
                 "model-workplace-regulation.pdf": ["How much is overtime paid?", "How long is annual leave after 5 years?", "ما مهلة الإشعار؟",
                                                    "What is the weekly rest?", "What is the capital of France?"]}
    out = []
    for filename, qs in questions.items():
        d = conn.execute("SELECT * FROM documents WHERE filename = ? ORDER BY created_at DESC LIMIT 1", (filename,)).fetchone()
        if d is None:
            continue
        tenant = conn.execute("SELECT * FROM tenants WHERE id = ?", (d["tenant_id"],)).fetchone()
        app.dependency_overrides[current_tenant] = (lambda row: (lambda: row))(tenant)  # no parameters: FastAPI would read one as a query field
        c = TestClient(app)
        sid = c.post(f"/v1/documents/{d['id']}/tutor/sessions", json={}).json()["id"]
        for q in qs:
            t, first = time.perf_counter(), None
            with c.stream("POST", f"/v1/tutor/sessions/{sid}/messages", json={"content": q}) as r:
                for line in r.iter_lines():
                    if line.startswith("event: delta") and first is None:
                        first = (time.perf_counter() - t) * 1000
            out.append({"document": filename, "question": q, "first_token_ms": round(first or 0), "total_ms": round((time.perf_counter() - t) * 1000)})
    ft = [o["first_token_ms"] for o in out]
    return {"questions": out, "first_token_p50_ms": pct(ft, 50), "first_token_p95_ms": pct(ft, 95), "target_p95_ms": 3000, "startup_warm_up_s": warm_s}


if __name__ == "__main__":
    result = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "fake_models": fake_baseline()}
    if LIVE:
        result["live_tutor"] = live_first_token()
    md = [f"# Performance baseline ({result['generated_at']})", "", "## API with deterministic fake models (no GPU)", "",
          f"- Upload → activities + knowledge (20-page demo book): {list(result['fake_models'].values())[0]} s", "",
          "| Endpoint | n | p50 ms | p95 ms | max ms |", "|---|---|---|---|---|"]
    md += [f"| {k} | {v['n']} | {v['p50_ms']} | {v['p95_ms']} | {v['max_ms']} |" for k, v in result["fake_models"]["endpoints"].items()]
    md += ["", "| Export | ms | bytes |", "|---|---|---|"] + [f"| {k} | {v['ms']} | {v['bytes']:,} |" for k, v in result["fake_models"]["exports"].items()]
    if LIVE:
        lt = result["live_tutor"]
        md += ["", "## Tutor time to first token (real local qwen3:8b, RTX 3050)", "",
               f"p50 **{lt['first_token_p50_ms']} ms** · p95 **{lt['first_token_p95_ms']} ms** (target p95 ≤ {lt['target_p95_ms']} ms) · server start + warm-up {lt['startup_warm_up_s']} s", "",
               "| Document | Question | First token ms | Total ms |", "|---|---|---|---|"] + [f"| {q['document']} | {q['question']} | {q['first_token_ms']} | {q['total_ms']} |" for q in lt["questions"]]
    out = HERE.parent / "reports" / f"perf-{time.strftime('%Y%m%d-%H%M%S')}"
    out.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
