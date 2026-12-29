"""Hybrid retrieval over a book's chunks: FTS5 keywords + embedding cosine, fused with reciprocal rank fusion.

ponytail: vectors are compared by brute force in numpy (fine for books of a few thousand chunks);
move to pgvector / an ANN index when libraries hold many large books.
"""
import json

import numpy as np

from ..text import search_norm

K_EACH = 10          # candidates taken from each retriever
RRF_K = 60           # standard reciprocal-rank-fusion constant
RELEVANT_COS = 0.41  # below this, nothing in the book is about the question (calibrated on 50 scenarios, evals/tutor_eval.py: 49/50; thin margin)
PAGE_BONUS = 1 / (RRF_K + 2)
# Keyword ranks count less than vector ranks: a full weight let same-language keyword noise outrank the right passage
# for cross-lingual questions (eval: Arabic question about an English page, hit@5 15/16 -> 16/16 at 0.6).
KEYWORD_WEIGHT = 0.6


def to_blob(vec: list[float]) -> bytes:
    v = np.asarray(vec, dtype=np.float32)
    n = float(np.linalg.norm(v))
    return (v / n if n else v).astype("<f4").tobytes()


def _keyword(conn, tenant_id: str, document_id: str, question: str) -> list[int]:
    terms = [t for t in search_norm(question).replace('"', " ").split() if len(t) > 1]
    if not terms:
        return []
    rows = conn.execute(
        "SELECT c.id FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid WHERE chunks_fts MATCH ? AND c.tenant_id = ? AND c.document_id = ? "
        "ORDER BY bm25(chunks_fts) LIMIT ?", (" OR ".join(f'"{t}"' for t in terms), tenant_id, document_id, K_EACH)).fetchall()
    return [r[0] for r in rows]


def _vector(conn, tenant_id: str, document_id: str, qvec: list[float] | None, model: str | None) -> tuple[list[int], dict[int, float]]:
    if qvec is None or model is None:
        return [], {}
    rows = conn.execute("SELECT id, embedding FROM chunks WHERE tenant_id = ? AND document_id = ? AND embed_model = ? AND embedding IS NOT NULL",
                        (tenant_id, document_id, model)).fetchall()
    if not rows:
        return [], {}
    ids = [r[0] for r in rows]
    matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(len(rows), -1)
    q = np.frombuffer(to_blob(qvec), dtype="<f4")
    scores = matrix @ q
    order = np.argsort(-scores)[:K_EACH]
    return [ids[i] for i in order], {ids[i]: float(scores[i]) for i in order}


def doc_embed_model(conn, document_id: str) -> str | None:
    r = conn.execute("SELECT embed_model FROM chunks WHERE document_id = ? AND embed_model IS NOT NULL LIMIT 1", (document_id,)).fetchone()
    return r[0] if r else None


def hybrid_search(conn, tenant_id: str, document_id: str, question: str, qvec: list[float] | None, model: str | None,
                  page: int | None = None, k: int = 5) -> dict:
    """Returns {"chunks": [...top k with scores], "relevant": bool, "max_cos": float|None, "mode": "hybrid"|"keyword"}.

    `relevant` gates the model call: with vectors, the best cosine must clear RELEVANT_COS (keyword overlap on a
    common word such as "cell" alone is not evidence); without vectors, any keyword hit counts.
    """
    kw = _keyword(conn, tenant_id, document_id, question)
    vec, cos = _vector(conn, tenant_id, document_id, qvec, model)
    fused: dict[int, float] = {}
    for weight, ranking in ((KEYWORD_WEIGHT, kw), (1.0, vec)):
        for rank, cid in enumerate(ranking):
            fused[cid] = fused.get(cid, 0.0) + weight / (RRF_K + rank + 1)
    if not fused:
        return {"chunks": [], "relevant": False, "max_cos": max(cos.values()) if cos else None, "mode": "hybrid" if vec else "keyword"}
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT c.id, c.page_no, p.label, c.heading, c.text, c.bbox, c.article, l.title AS lesson FROM chunks c "
        f"JOIN pages p ON p.document_id = c.document_id AND p.page_no = c.page_no LEFT JOIN lessons l ON l.id = c.lesson_id "
        f"WHERE c.id IN ({','.join('?' * len(fused))})", list(fused))}
    if page is not None:  # questions asked from a page lean towards that page and its neighbour
        for cid, r in rows.items():
            if abs(r["page_no"] - page) <= 1:
                fused[cid] += PAGE_BONUS
    top = sorted(fused, key=lambda c: -fused[c])[:k]
    max_cos = max(cos.values()) if cos else None
    relevant = (max_cos >= RELEVANT_COS) if cos else bool(kw)
    return {
        "chunks": [{"chunk_id": c, "page": rows[c]["page_no"], "label": rows[c]["label"], "lesson": rows[c]["lesson"], "heading": rows[c]["heading"], "article": rows[c]["article"],
                    "text": rows[c]["text"], "bbox": json.loads(rows[c]["bbox"]), "cos": round(cos[c], 3) if c in cos else None,
                    "keyword_rank": kw.index(c) + 1 if c in kw else None, "score": round(fused[c], 4)} for c in top],
        "relevant": relevant, "max_cos": round(max_cos, 3) if max_cos is not None else None, "mode": "hybrid" if cos else "keyword",
    }
