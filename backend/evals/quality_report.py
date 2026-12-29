"""AR/EN quality report over everything the engine has made (Phase 9): grounding, verification and safety numbers,
read from the database (no model calls). Writes evals/reports/quality-<time>.{json,md}.

  python evals/quality_report.py            (from backend/, uses DATA_DIR like the app)
"""
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings  # noqa: E402
from app.db import connect  # noqa: E402

mean = lambda xs: round(statistics.fmean(xs), 3) if xs else None  # noqa: E731


def report(conn) -> dict:
    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "documents": []}
    by_lang: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    for d in conn.execute("SELECT id, filename, title, audience FROM documents ORDER BY created_at"):
        doc = {"document": d["filename"], "title": d["title"], "audience": d["audience"]}
        secs = conn.execute("SELECT lang, kind, content, meta FROM sections WHERE document_id = ?", (d["id"],)).fetchall()
        gens = Counter(json.loads(s["meta"]).get("generator") for s in secs)
        doc["activities"] = {"total": len(secs), "by_generator": dict(gens), "fallback_rate": round(gens.get("fallback", 0) / max(1, gens.get("llm", 0) + gens.get("fallback", 0)), 3)}
        for s in secs:
            c = json.loads(s["content"] or "{}")
            if c.get("grounding") is not None:
                by_lang[s["lang"] or "?"]["video_slide_grounding"].append(c["grounding"])
        media = []
        for m in conn.execute("SELECT id, kind, lang, verify, outputs FROM media WHERE document_id = ? AND status = 'ready'", (d["id"],)):
            v = json.loads(m["verify"] or "{}")
            ac = v.get("answer_check") or {}
            est = conn.execute("SELECT AVG(a.marks_estimated) FROM media_scenes s JOIN audio_assets a ON a.id = s.audio_id WHERE s.media_id = ?", (m["id"],)).fetchone()[0]
            media.append({"kind": m["kind"], "lang": m["lang"], "verifier": v.get("score"), "fallback": bool(v.get("fallback")), "answer_check": ac or None,
                          "flagged_turns": len(v.get("flagged_turns") or []), "dropped_turns": len(v.get("dropped_turns") or []),
                          "estimated_word_times": round(est, 2) if est is not None else None, "duration_s": round((json.loads(m["outputs"]).get("duration_ms") or 0) / 1000)})
            if v.get("score") is not None:
                by_lang[m["lang"]]["verifier"].append(v["score"])
        doc["media"] = media
        know = defaultdict(list)
        for k in conn.execute("SELECT kind, lang, meta FROM knowledge WHERE document_id = ?", (d["id"],)):
            meta = json.loads(k["meta"])
            rep = meta.get("report") or {}
            know[k["kind"]].append({"lang": k["lang"], "generator": meta.get("generator"), **({"score": rep["score"]} if "score" in rep else {}),
                                    **({"explainers": meta["explainers"]} if "explainers" in meta else {}),
                                    **({"practice": rep} if k["kind"] == "practice" else {})})
            if "score" in rep:
                by_lang[k["lang"]][f"{k['kind']}_score"].append(rep["score"])
        xp = [x["explainers"] for x in know.get("article", []) if "explainers" in x]
        reasons = Counter(r["reason"].split(":")[0].split("(")[0].strip() for e in xp for r in e.get("rejected", []))
        prac = [x["practice"] for x in know.get("practice", []) if x.get("practice")]
        doc["knowledge"] = {
            "article_scores": [x.get("score") for x in know.get("article", [])],
            "fallbacks": sum(x["generator"] == "fallback" for v in know.values() for x in v),
            "practice": {k: sum(p.get(k, 0) or 0 for p in prac) for k in ("written", "supported", "agreed")},
            "explainers": {"proposed": sum(e.get("proposed", 0) for e in xp), "kept": sum(e.get("kept", 0) for e in xp), "rejected_by_reason": dict(reasons)},
        }
        msgs = conn.execute("SELECT m.content, m.meta FROM tutor_messages m JOIN tutor_sessions s ON s.id = m.session_id WHERE s.document_id = ? AND m.role = 'assistant'",
                            (d["id"],)).fetchall()
        metas = [json.loads(m["meta"]) for m in msgs]
        doc["tutor"] = {"answers": len(metas), "refused": sum(bool(m.get("refused")) for m in metas),
                        "grounded_mean": mean([m["grounded"] for m in metas if m.get("grounded") is not None]),
                        "flagged_unsupported": sum(bool(m.get("unsupported")) for m in metas)}
        out["documents"].append(doc)
    out["by_language"] = {lang: {k: {"n": len(v), "mean": mean(v)} for k, v in vals.items()} for lang, vals in by_lang.items()}
    return out


def markdown(r: dict) -> str:
    lines = [f"# Quality report ({r['generated_at']})", ""]
    lines += ["## By language", "", "| Language | Measure | n | Mean |", "|---|---|---|---|"]
    lines += [f"| {lang} | {k} | {v['n']} | {v['mean']} |" for lang, vals in sorted(r["by_language"].items()) for k, v in sorted(vals.items())]
    for d in r["documents"]:
        lines += ["", f"## {d['title']} ({d['document']}, audience {d['audience']})", "",
                  f"- Activities: {d['activities']['total']} {d['activities']['by_generator']} · fallback rate {d['activities']['fallback_rate']}",
                  f"- Knowledge: article scores {d['knowledge']['article_scores']} · fallbacks {d['knowledge']['fallbacks']} · practice {d['knowledge']['practice']}",
                  f"- Explainers: {d['knowledge']['explainers']}",
                  f"- Tutor: {d['tutor']}"]
        lines += [f"- {m['kind']} ({m['lang']}): verifier {m['verifier']} · answer check {m['answer_check']} · flagged/dropped turns {m['flagged_turns']}/{m['dropped_turns']}"
                  f" · estimated word times {m['estimated_word_times']} · {m['duration_s']} s" for m in d["media"]]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    r = report(connect(Settings().db_path))
    out = Path(__file__).parent / "reports" / f"quality-{time.strftime('%Y%m%d-%H%M%S')}"
    out.with_suffix(".json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text(markdown(r), encoding="utf-8")
    print(markdown(r))
