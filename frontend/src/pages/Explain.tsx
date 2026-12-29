import { useEffect, useState } from "react";
import { createMedia, getArticle, getDocument, getExplainers, getKnowledge, type Article, type DocDetail, type Explainer as Spec, type Knowledge } from "../api";
import Explainer from "../components/Explainer";
import { mediaHref } from "../components/StudioPanel";
import { useI18n } from "../i18n";
import { Karaoke, useSpeech, VoiceNotes } from "../speech";

// Recording 3, "Explanation" (الشرح): one article per chapter, with tags, reading time, page citations, and links to the
// chapter's dialogue, the book and the full text.
export default function Explain({ docId, unitId }: { docId: string; unitId?: string }) {
  const { t } = useI18n();
  const speech = useSpeech();
  const [k, setK] = useState<Knowledge | null>(null);
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [a, setA] = useState<Article | null>(null);
  const [specs, setSpecs] = useState<Spec[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    getKnowledge(docId).then(setK, (e) => setError(String(e.message ?? e)));
    getDocument(docId).then(setDoc);
  }, [docId]);
  const unit = unitId ?? k?.units.find((u) => u.article)?.unit_id;
  useEffect(() => {
    setA(null);
    speech.stop();
    if (unit) getArticle(docId, unit).then(setA, (e) => setError(String(e.message ?? e)));
    if (unit) getExplainers(docId, unit).then(setSpecs, () => setSpecs([]));
  }, [docId, unit]);

  if (error) return <p className="card notice error">{error}</p>;
  if (!k || !doc) return <p>{t("loading")}</p>;
  const pages = a ? doc.pages.filter((p) => p.page >= a.start_page && p.page <= a.end_page) : [];
  const parts = a ? [a.title, a.intro, ...a.sections.flatMap((s) => [s.heading, s.body]), a.takeaway].filter(Boolean) : [];
  const readAll = parts.join("\n");
  // Karaoke inside one paragraph of the whole article being read: shift the spoken offset by the paragraph's start.
  const spoken = (text: string) => {
    if (!speech.state.speaking || speech.state.text !== readAll) return -1;
    return speech.state.charIndex - parts.slice(0, parts.indexOf(text)).reduce((n, x) => n + x.length + 1, 0);
  };
  const makeDialogue = () => unit && createMedia(docId, "dialogue", unit).then((m) => (location.hash = mediaHref(m)), (e) => setError(String(e.message ?? e)));

  return (
    <section className="explain">
      <div className="row">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <nav className="chapter-tabs" aria-label={t("explanation")}>
          {k.units.filter((u) => u.article).map((u) => (
            <a key={u.unit_id} href={`#/books/${docId}/explain/${u.unit_id}`} className={`chip ${u.unit_id === unit ? "on" : ""}`} dir="auto">{u.title}</a>
          ))}
        </nav>
      </div>
      {!a ? (
        <p>{t("loading")}</p>
      ) : (
        <article className="card article" lang={a.lang} dir={a.lang === "ar" ? "rtl" : "ltr"}>
          <p className="muted small">{a.unit} · {t("minRead", { n: a.reading_minutes })}</p>
          <h1>{a.title}</h1>
          {a.tags.length > 0 && <p className="chips">{a.tags.map((tag) => <span key={tag} className="chip static">{tag}</span>)}</p>}
          <div className="row article-links">
            <button className="btn small" onClick={() => (speech.state.speaking ? speech.stop() : speech.speak(readAll, a.lang))}>🔊 {speech.state.speaking ? t("stop") : t("listenArticle")}</button>
            {a.dialogue?.status === "ready" ? (
              <a className="btn small" href={`#/books/${docId}/media/${a.dialogue.id}`}>🎧 {t("listenDialogue")}</a>
            ) : a.dialogue ? (
              <a className="btn small" href={`#/books/${docId}/media/${a.dialogue.id}/replay`}>🎧 {t("listenDialogue")}</a>
            ) : (
              <button className="btn small" onClick={makeDialogue}>🎧 {t("makeDialogue")}</button>
            )}
            <a className="btn small" href={`#/books/${docId}/read/${a.start_page}`}>📖 {t("openInBook")}</a>
          </div>
          <VoiceNotes speech={speech} t={t} />
          {a.intro && <p className="lead"><Karaoke text={a.intro} charIndex={spoken(a.intro)} /></p>}
          {a.sections.map((s, i) => (
            <section key={i}>
              <h2><Karaoke text={s.heading} charIndex={spoken(s.heading)} /></h2>
              <p><Karaoke text={s.body} charIndex={spoken(s.body)} /></p>
              <p className="cites">
                {s.pages.map((p) => <a key={p.page} className="cite" href={`#/books/${docId}/read/${p.page}`}>{t("pageN", { n: p.label })}</a>)}
              </p>
            </section>
          ))}
          {specs.length > 0 && <h2>{t("tryIt")}</h2>}
          {specs.map((s) => <Explainer key={s.id} spec={s} onCite={(p) => (location.hash = `#/books/${docId}/flip/${p}`)} />)}
          {a.takeaway && <p className="takeaway">💡 <Karaoke text={a.takeaway} charIndex={spoken(a.takeaway)} /></p>}
          <p className="muted small">{a.generator === "fallback" ? t("fromTheBook") : a.review === "approved" ? t("teacherApproved") : t("aiMedia")}</p>
          <details className="full-text">
            <summary>{t("fullText")}</summary>
            {pages.map((p) => (
              <div key={p.page}>
                <h3>{t("pageN", { n: p.label })}</h3>
                <p dir="auto">{p.text}</p>
              </div>
            ))}
          </details>
        </article>
      )}
    </section>
  );
}
