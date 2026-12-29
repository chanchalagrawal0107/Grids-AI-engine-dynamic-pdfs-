import { useEffect, useState } from "react";
import { decide, getReview, type ReviewItem, type ReviewState } from "../api";
import { useI18n, type MsgKey } from "../i18n";

const FILTERS: (ReviewState | "all")[] = ["unreviewed", "approved", "rejected", "all"];

// Educator review (PDF E04): every AI-written item of the book, to approve or reject. Rejected questions leave the
// practice bank and rejected activities leave the reader.
export default function Review({ docId }: { docId: string }) {
  const { t } = useI18n();
  const [status, setStatus] = useState<ReviewState | "all">("unreviewed");
  const [items, setItems] = useState<ReviewItem[]>([]);
  const [counts, setCounts] = useState<Record<ReviewState, number> | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState("");

  const load = () => getReview(docId, status).then((r) => (setItems(r.items), setCounts(r.counts)), (e) => setError(String(e.message ?? e)));
  useEffect(() => {
    load();
  }, [docId, status]);

  const act = (item: ReviewItem, decision: ReviewState) => decide(docId, item, decision, notes[item.id]).then(load, (e) => setError(String(e.message ?? e)));
  const open = (i: ReviewItem) =>
    i.type === "media" ? `#/books/${docId}/media/${i.id}` : i.type === "section" && i.page ? `#/books/${docId}/read/${i.page}/${i.id}`
      : i.type === "question" ? `#/books/${docId}/practice` : i.kind === "mindmap" ? `#/books/${docId}/map` : i.kind === "article" ? `#/books/${docId}/explain` : `#/books/${docId}`;

  return (
    <section className="review-page">
      <div className="row">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <h1 className="grow">{t("review")}</h1>
      </div>
      <p className="muted small">{t("reviewHint")}</p>
      <p className="chips" role="tablist">
        {FILTERS.map((f) => (
          <button key={f} role="tab" aria-selected={status === f} className={`chip ${status === f ? "on" : ""}`} onClick={() => setStatus(f)}>
            {t(`rv_${f}` as MsgKey)}{counts && f !== "all" ? ` (${counts[f]})` : ""}
          </button>
        ))}
      </p>
      {error && <p className="notice error">{error}</p>}
      {items.length === 0 && <p className="card muted">{t("nothingToReview")}</p>}
      <ul className="review-list">
        {items.map((i) => (
          <li key={`${i.type}:${i.id}`} className={`card review-item rv-${i.review}`}>
            <div className="row">
              <span className="badge">{t(`rt_${i.type}` as MsgKey)} · {i.kind}</span>
              {i.page && <span className="muted small">{t("pageN", { n: i.page })}</span>}
              {i.score != null && <span className="muted small">{t("supportScore", { s: Math.round(i.score <= 1 ? i.score * 100 : i.score) })}</span>}
              <a className="grow small" href={open(i)}>{t("openMedia")}</a>
            </div>
            <b dir="auto">{i.title}</b>
            <p dir="auto" className="small">{i.preview}</p>
            {i.unsupported.length > 0 && <p className="small">{t("notInBook")}: {i.unsupported.slice(0, 12).map((w) => <span key={w} className="ai-tag">{w}</span>)}</p>}
            <div className="row">
              <input className="grow" placeholder={t("reviewNote")} value={notes[i.id] ?? i.note ?? ""} onChange={(e) => setNotes({ ...notes, [i.id]: e.target.value })} dir="auto" />
              <button className="btn small" disabled={i.review === "approved"} onClick={() => act(i, "approved")}>✔ {t("approve")}</button>
              <button className="btn small ghost-red" disabled={i.review === "rejected"} onClick={() => act(i, "rejected")}>✖ {t("reject")}</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
