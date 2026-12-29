import { useEffect, useState } from "react";
import { deleteDocument, getDocument, listSections, processDocument, searchDocument, type DocDetail, type SearchHit, type Section } from "../api";
import { KIND_ICON } from "../components/Activities";
import BookHome, { Cover, lastPage } from "../components/BookHome";
import LessonBoard from "../components/LessonBoard";
import StudioPanel from "../components/StudioPanel";
import TutorChat from "../components/TutorChat";
import { useSpeech } from "../speech";
import { useI18n, type MsgKey } from "../i18n";

export default function Book({ docId }: { docId: string }) {
  const { t, lang } = useI18n();
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [sections, setSections] = useState<Section[] | null>(null);
  const [chat, setChat] = useState(false);
  const speech = useSpeech();

  useEffect(() => {
    getDocument(docId).then(setDoc, (e) => setError(String(e.message ?? e)));
    listSections(docId).then(setSections, () => setSections([]));
  }, [docId]);

  if (error) return <p className="card notice error">{error}</p>;
  if (!doc) return <p>{t("loading")}</p>;
  if (doc.status === "processing") {
    location.hash = `#/books/${docId}/replay`;
    return null;
  }

  const flagged = doc.pages.filter((p) => p.flags.length);
  const subject = lang === "ar" ? doc.subject_ar || doc.subject_en : doc.subject_en;

  return (
    <section className="book">
      <div className="book-head card">
        <Cover title={doc.title ?? doc.filename} subtitle={doc.title_alt ?? subject ?? undefined} />
        <div className="grow">
          <h1 dir="auto">{doc.title ?? doc.filename}</h1>
          {doc.title_alt && <p dir="auto" className="muted">{doc.title_alt}</p>}
          <p className="facts">
            {subject && <span dir="auto">{subject}</span>}
            {doc.grade && <span>{t("gradeN", { n: doc.grade })}</span>}
            {doc.part && <span>{t("part")} {doc.part}</span>}
            <span>{doc.page_count} {t("pages")}</span>
            <span>{doc.units} {t("units")}</span>
            <span>{doc.lessons} {t("lessons")}</span>
            <span className={`badge st-${doc.status}`}>{t(`status_${doc.status}` as MsgKey)}</span>
          </p>
          {sections && sections.length > 0 && (
            <p className="facts">
              {(["video", "listen", "dialogue", "game", "quiz"] as const).map((k) => (
                <span key={k} className={`kind-badge k-${k}`}>{KIND_ICON[k]} {sections.filter((s) => s.kind === k).length} {t(`kind_${k}` as MsgKey)}</span>
              ))}
            </p>
          )}
          <div className="row">
            {lastPage(docId) && <a className="btn primary" href={`#/books/${docId}/${["general", "professional"].includes(doc.audience) ? "flip" : "read"}/${lastPage(docId)}`}>{t("continueReading")}</a>}
            <a className={`btn ${["general", "professional"].includes(doc.audience) && !lastPage(docId) ? "primary" : ""}`} href={`#/books/${docId}/flip`}>📖 {t("readTheBook")}</a>
            {sections && sections.length > 0 ? (
              <a className={`btn ${lastPage(docId) ? "" : "primary"}`} href={`#/books/${docId}/read`}>{t("openForKids")}</a>
            ) : (
              <button className="btn primary" onClick={() => processDocument(docId).then(() => (location.hash = `#/books/${docId}/replay`))}>
                {t("buildActivities")}
              </button>
            )}
            <button className="btn" onClick={() => setChat(true)}>{t("askBook")}</button>
            <a className="btn ghost-red" href={`#/books/${docId}/replay`}>
              {t("watchEngine")}
            </a>
            <button
              className="btn ghost-red"
              onClick={() => confirm(t("confirmDelete")) && deleteDocument(docId).then(() => (location.hash = "#/"))}
            >
              {t("delete")}
            </button>
          </div>
        </div>
      </div>

      {doc.outline.length > 0 && <BookHome doc={doc} />}
      {doc.outline_meta.source === "heuristic" && <p className="muted small">{t("outlineHeuristic")}</p>}
      <LessonBoard units={doc.outline} pages={doc.pages} />
      {doc.outline.length > 0 && <StudioPanel doc={doc} />}

      <form
        className="card search"
        onSubmit={(e) => {
          e.preventDefault();
          if (q.trim()) searchDocument(docId, q.trim()).then(setHits);
        }}
      >
        <label htmlFor="q">
          <b>{t("search")}</b>
        </label>
        <div className="row">
          <input id="q" className="grow" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("searchPlaceholder")} dir="auto" />
          <button className="btn">{t("search")}</button>
        </div>
        {hits && (
          <ul className="hits">
            {hits.length === 0 && <li className="muted">{t("noResults")}</li>}
            {hits.map((h) => (
              <li key={h.chunk_id}>
                <img src={doc.pages.find((p) => p.page === h.page)?.thumb_url} alt="" />
                <div>
                  <b>{t("pageN", { n: h.label })}</b>
                  {h.lesson && <span className="muted" dir="auto"> · {h.lesson}</span>}
                  <p dir="auto">{h.text}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </form>

      {chat && <TutorChat docId={docId} speech={speech} onClose={() => setChat(false)} onCite={(c) => (location.hash = `#/books/${docId}/read/${c.page}`)} />}

      {flagged.length > 0 && (
        <div className="card flagged-list">
          <h2>{t("flaggedPages")}</h2>
          {flagged.map((p) => (
            <div key={p.page} className="row">
              <img src={p.thumb_url} alt="" />
              <span>
                <b>{t("pageN", { n: p.label })}</b> — {t(p.flags.includes("summary_failed") ? "summaryFailed" : "scannedFlag")}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
