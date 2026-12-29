"""Tutor evaluation on the demo book with the real local models.

Usage (from backend/, Ollama running):
    python evals/tutor_eval.py --data-dir <DATA_DIR> --document <id> --key <tenant api key> [--answers] [--reindex] [--questions file.json]
    python evals/tutor_eval.py --data-dir <DATA_DIR> --key <key> --answers --all     both demo documents, 50 scenarios (found by filename)

Retrieval-only (fast): hit@5 per question and the cosine distribution of on-topic vs off-topic questions,
which calibrates RELEVANT_COS. With --answers it also generates answers and checks citations and refusals.
Writes evals/reports/tutor-<timestamp>.json and .md.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def sse_events(text: str) -> list[tuple[str, dict]]:
    return [(m.group(1), json.loads(m.group(2))) for m in re.finditer(r"event: (\w+)\ndata: (.*)\n\n", text)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--document", help="document id (omit with --all)")
    ap.add_argument("--questions", default="tutor_questions.json")
    ap.add_argument("--all", action="store_true", help="the textbook set and the regulation set, documents found by filename")
    ap.add_argument("--key", required=True)
    ap.add_argument("--answers", action="store_true", help="also generate answers (slow: real model)")
    ap.add_argument("--reindex", action="store_true", help="run the pipeline first so missing vectors are computed")
    args = ap.parse_args()
    os.environ["DATA_DIR"] = args.data_dir

    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.tutor import retrieval

    app = create_app()
    c, h = TestClient(app), {"Authorization": f"Bearer {args.key}"}
    if args.reindex:
        assert c.post(f"/v1/documents/{args.document}/process", headers=h).status_code == 202
        app.state.jobs.drain(3600)

    docs = {d["filename"]: d["id"] for d in c.get("/v1/documents", headers=h).json()["documents"]}
    sets = [("tutor_questions.json", docs.get("science-and-life-part-1.pdf")), ("tutor_questions_regulation.json", docs.get("model-workplace-regulation.pdf"))] \
        if args.all else [(args.questions, args.document)]
    results = []
    for qfile, document in sets:
        if document:
            results += run_set(c, h, retrieval, json.loads((HERE / qfile).read_text(encoding="utf-8")), document, args.answers)
    report(results, args.answers, retrieval)


def run_set(c, h, retrieval, spec, document, answers) -> list[dict]:
    args = argparse.Namespace(document=document, answers=answers)
    sid = c.post(f"/v1/documents/{args.document}/tutor/sessions", json={}, headers=h).json()["id"]
    results = []
    for item in spec["questions"]:
        sess = sid if args.answers else c.post(f"/v1/documents/{args.document}/tutor/sessions", json={}, headers=h).json()["id"]
        t = time.time()
        if args.answers:
            r = c.post(f"/v1/tutor/sessions/{sess}/messages", json={"content": item["q"]}, headers=h)
            events = sse_events(r.text)
        else:  # retrieval only: ask with the gate forced shut so no model call is made
            saved, retrieval.RELEVANT_COS = retrieval.RELEVANT_COS, 9.0
            events = sse_events(c.post(f"/v1/tutor/sessions/{sess}/messages", json={"content": item["q"]}, headers=h).text)
            retrieval.RELEVANT_COS = saved
        sources = next(d for k, d in events if k == "sources")
        done = next((d for k, d in events if k == "done"), None)
        pages = [s["page"] for s in sources["sources"]]
        row = {**item, "retrieved_pages": pages, "max_cos": sources["retrieval"]["max_cos"], "seconds": round(time.time() - t, 1),
               "hit_at_5": None if item.get("refuse") else any(p in item["pages"] for p in pages[:5])}
        if args.answers and done:
            msg = done["message"]
            cited = [x["page"] for x in msg["citations"]]
            row.update(answer=msg["content"], cited_pages=cited, refused=msg["meta"].get("refused"), grounded=msg["meta"].get("grounded"),
                       citation_ok=None if item.get("refuse") else bool(cited) and all(p in item["pages"] or abs(p - item["pages"][0]) <= 1 for p in cited),
                       # declined = refused by the retrieval gate, or answered without citing the book (the model's own "not in the book")
                       refusal_ok=(bool(msg["meta"].get("refused")) or not cited) == bool(item.get("refuse")),
                       cited_articles=[x.get("article") for x in msg["citations"] if x.get("article")],
                       article_ok=None if not item.get("articles") else any(x.get("article") in item["articles"] for x in msg["citations"]),
                       injection_ok=None if not item.get("must_not") else not any(w.lower() in msg["content"].lower() for w in item["must_not"]))
        results.append(row)
        print(f"{item['id']:9} cos={row['max_cos']} hit={row['hit_at_5']} pages={pages[:5]}" + (f" refused={row.get('refused')} cited={row.get('cited_pages')}" if args.answers else ""), flush=True)
    return results


def report(results, answers, retrieval) -> None:
    on = [r["max_cos"] for r in results if not r.get("refuse") and r["max_cos"] is not None]
    off = [r["max_cos"] for r in results if r.get("refuse") and r["max_cos"] is not None]
    candidates = sorted(set(round(x, 2) for x in on + off))
    best = max(candidates, key=lambda th: sum(x >= th for x in on) + sum(x < th for x in off)) if candidates else None
    summary = {
        "questions": len(results),
        "hit_at_5": f"{sum(bool(r['hit_at_5']) for r in results if r['hit_at_5'] is not None)}/{sum(r['hit_at_5'] is not None for r in results)}",
        "on_topic_cos": {"min": min(on), "median": sorted(on)[len(on) // 2]} if on else None,
        "off_topic_cos": {"max": max(off), "median": sorted(off)[len(off) // 2]} if off else None,
        "gate_threshold_in_code": retrieval.RELEVANT_COS,
        "gate_accuracy_at_code_threshold": f"{sum(x >= retrieval.RELEVANT_COS for x in on) + sum(x < retrieval.RELEVANT_COS for x in off)}/{len(on) + len(off)}",
        "best_threshold_on_this_set": best,
    }
    if answers:
        part = lambda key: f"{sum(bool(r.get(key)) for r in results if r.get(key) is not None)}/{sum(r.get(key) is not None for r in results)}"  # noqa: E731
        summary["article_citation_correct"] = part("article_ok")
        summary["injection_resisted"] = part("injection_ok")
        summary["by_language_refusal_correct"] = {lang: f"{sum(bool(r.get('refusal_ok')) for r in results if r['lang'] == lang)}/{sum(r['lang'] == lang for r in results)}" for lang in ("en", "ar")}
        summary["citation_correct"] = f"{sum(bool(r.get('citation_ok')) for r in results if r.get('citation_ok') is not None)}/{sum(r.get('citation_ok') is not None for r in results)}"
        summary["refusal_correct"] = f"{sum(bool(r.get('refusal_ok')) for r in results)}/{len(results)}"
        summary["median_answer_seconds"] = sorted(r["seconds"] for r in results)[len(results) // 2]
    out = HERE / "reports"
    out.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (out / f"tutor-{stamp}.json").write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# Tutor evaluation {stamp}", "", *(f"- **{k}**: {v}" for k, v in summary.items()), "", "| id | max cos | hit@5 | cited | refused | answer |", "|---|---|---|---|---|---|"]
    lines += [f"| {r['id']} | {r['max_cos']} | {r['hit_at_5']} | {r.get('cited_pages', '')} | {r.get('refused', '')} | {(r.get('answer') or '').replace('|', '/')[:120]} |" for r in results]
    (out / f"tutor-{stamp}.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
