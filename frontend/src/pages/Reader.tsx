import { useEffect, useMemo, useState } from "react";
import { getDocument, getProgress, learnerId, listSections, putProgress, type DocDetail, type Progress, type Section } from "../api";
import SectionModal, { KIND_ICON } from "../components/Activities";
import Hala from "../components/Hala";
import TutorChat from "../components/TutorChat";
import { useI18n, type MsgKey } from "../i18n";
import { Karaoke, useSpeech, VoiceNotes } from "../speech";

// Recording 1: the interactive book for children.
export default function Reader({ docId, startPage, openSection, ask }: { docId: string; startPage?: number; openSection?: string; ask?: string }) {
  const { t } = useI18n();
  const speech = useSpeech();
  const learner = useMemo(learnerId, []);
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [sections, setSections] = useState<Section[]>([]);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [open, setOpen] = useState<Section | null>(null);
  const [rate, setRate] = useState(1);
  const [bubble, setBubble] = useState<string | null>(null);
  const [chat, setChat] = useState(Boolean(ask));  // shareable link: #/books/<id>/read/<page>/ask/<question>

  useEffect(() => {
    getDocument(docId).then(setDoc);
    listSections(docId).then((every) => {
      const all = every.filter((s) => s.review !== "rejected");  // a teacher rejected it (review queue)
      setSections(all);
      const deep = openSection && all.find((s) => s.id === openSection);  // deep link to one activity
      if (deep) setOpen(deep);
    });
    getProgress(docId, learner).then(setProgress);
  }, [docId]);

  const spreads = useMemo(() => {
    if (!doc) return [] as number[][];
    const out: number[][] = [[1]];
    for (let p = 2; p <= doc.page_count; p += 2) out.push(p + 1 <= doc.page_count ? [p, p + 1] : [p]);
    return out;
  }, [doc]);
  const firstLessonPage = doc?.outline[0]?.lessons[0]?.start_page ?? 1;
  const si = Math.max(0, spreads.findIndex((s) => s.includes(startPage ?? firstLessonPage)));
  const go = (k: number) => {
    speech.stop();
    const page = spreads[Math.min(Math.max(k, 0), spreads.length - 1)][0];
    try {
      localStorage.setItem(`lastPage:${docId}`, String(page));  // "Continue reading" on the book home
    } catch {
      /* storage unavailable */
    }
    location.hash = `#/books/${docId}/read/${page}`;
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (open) return;
      const forward = document.documentElement.dir === "rtl" ? "ArrowLeft" : "ArrowRight";
      if (e.key === forward) go(si + 1);
      else if (e.key === (forward === "ArrowLeft" ? "ArrowRight" : "ArrowLeft")) go(si - 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!doc) return <p>{t("loading")}</p>;
  const pageNos = spreads[si] ?? [1];
  const pages = pageNos.map((n) => doc.pages.find((p) => p.page === n)!).filter(Boolean);
  // Arabic spreads read right-to-left (lower page on the right), even inside a mostly English book.
  const bookRtl = pages.every((p) => p.lang === "ar") || (pages.every((p) => !p.lang) && doc.pages.filter((p) => p.lang === "ar").length > doc.pages.filter((p) => p.lang === "en").length);
  const unit = doc.outline.find((u) => u.start_page <= pageNos[0] && pageNos[0] <= u.end_page);
  const lesson = unit?.lessons.find((l) => l.start_page <= pageNos[pageNos.length - 1] && pageNos[0] <= l.end_page);
  const onSpread = sections.filter((s) => pageNos.includes(s.page));
  const stars = lesson?.id && progress?.lessons[lesson.id] ? progress.lessons[lesson.id].stars : 0;
  const done = (s: Section) => progress?.completed && s.id in progress.completed;
  const label = (n: number) => doc.pages.find((p) => p.page === n)?.label ?? n;
  const readLang = pages.find((p) => p.lang)?.lang ?? "en";
  const readText = pages.map((p) => p.text).join("\n");
  const reading = speech.state.speaking && speech.state.text === readText;
  const sentence = reading ? currentSentence(readText, speech.state.charIndex) : null;

  async function complete(s: Section, score: number | null) {
    setOpen(null);
    speech.stop();
    setProgress(await putProgress(docId, learner, s.id, score));
    setBubble(t("praise"));
  }

  return (
    <section className="reader">
      <header className="reader-head">
        <a className="round-btn" href={`#/books/${docId}`} aria-label={t("back")}>‹</a>
        <div className="grow">
          <h1 dir="auto">{doc.title}</h1>
          {unit && <p className="muted" dir="auto">{unit.title}</p>}
        </div>
        <span className="page-pill">{t("pagesOf", { a: label(pageNos[0]), b: label(pageNos[pageNos.length - 1]), n: doc.page_count })}</span>
      </header>

      <div className="reader-body">
        <aside className="side card">
          <div className="side-hala">
            <Hala mood={reading ? "talking" : bubble ? "happy" : "neutral"} size={64} />
            <b>{t("teacherHala")}</b>
          </div>
          <p className="bubble small-bubble" dir="auto">{bubble ?? (unit ? `${unit.title}. ${t("letsDiscover")}` : t("letsDiscover"))}</p>
          {lesson && (
            <div className="lesson-card">
              <b dir="auto">{lesson.title}</b>
              <div className="stars">{[0, 1, 2].map((k) => <span key={k} className={k < stars ? "on" : ""}>★</span>)}</div>
            </div>
          )}
          {!reading ? (
            <button className="btn read-me" onClick={() => speech.speak(readText, readLang, { rate })} disabled={!readText.trim()}>
              🔊 {t("readToMe")}
            </button>
          ) : (
            <div className="read-controls">
              <button className="btn" onClick={speech.state.paused ? speech.resume : speech.pause}>{speech.state.paused ? t("resume") : t("pause")}</button>
              <button className="btn" onClick={() => {
                const r = rate === 1 ? 0.75 : 1;
                setRate(r);
                speech.speak(readText, readLang, { rate: r });
              }}>{rate === 1 ? t("slower") : t("normalSpeed")}</button>
              <button className="btn" onClick={speech.stop}>{t("stop")}</button>
            </div>
          )}
          <h3>{t("pageSections")}</h3>
          <p className="muted small">{t("tapSection")}</p>
          <ul className="sec-list">
            {onSpread.map((s) => (
              <li key={s.id}>
                <button className={`sec-item k-${s.kind}`} onClick={() => (speech.stop(), setOpen(s))}>
                  <span className="sec-icon">{KIND_ICON[s.kind]}</span>
                  <span className="grow">
                    <small>{t(`kind_${s.kind}` as MsgKey)}</small>
                    <span dir="auto">{s.title}</span>
                  </span>
                  <span className="page-badge">{done(s) ? "✓" : label(s.page)}</span>
                </button>
              </li>
            ))}
            {onSpread.length === 0 && <li className="muted small">{t("noSections")}</li>}
          </ul>
          <button className="btn talk-btn" onClick={() => (speech.stop(), setChat(true))}>{t("talkToHala")}</button>
        </aside>

        <div className="spread-wrap">
          <button className="arrow" onClick={() => go(si - 1)} disabled={si === 0} aria-label={t("prevPage")}>‹</button>
          <div className={`spread ${bookRtl ? "rtl-book" : ""}`} dir="ltr">
            {pages.map((p) => (
              <div key={p.page} className="book-page" style={{ aspectRatio: `${p.width} / ${p.height}` }}>
                <img src={p.image_url} alt={t("pageN", { n: p.label })} />
                {sections.filter((s) => s.page === p.page).map((s) => (
                  <button
                    key={s.id}
                    className={`overlay k-${s.kind}`}
                    style={{ left: `${(s.bbox[0] / p.width) * 100}%`, top: `${(s.bbox[1] / p.height) * 100}%`, width: `${((s.bbox[2] - s.bbox[0]) / p.width) * 100}%`, height: `${((s.bbox[3] - s.bbox[1]) / p.height) * 100}%` }}
                    onClick={() => (speech.stop(), setOpen(s))}
                    aria-label={`${t(`kind_${s.kind}` as MsgKey)}: ${s.title}`}
                  >
                    <span className={`kind-badge k-${s.kind}`}>{KIND_ICON[s.kind]} {t(`kind_${s.kind}` as MsgKey)}{done(s) ? " ✓" : ""}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
          <button className="arrow" onClick={() => go(si + 1)} disabled={si >= spreads.length - 1} aria-label={t("nextPage")}>›</button>
        </div>
      </div>

      {sentence && (
        <div className="karaoke-bar">
          <Hala mood="talking" size={48} />
          <p>
            <Karaoke text={sentence.text} charIndex={speech.state.charIndex - sentence.start} />
          </p>
          <VoiceNotes speech={speech} t={t} />
        </div>
      )}

      {chat && (
        <TutorChat docId={docId} page={pageNos[0]} speech={speech} initialQuestion={ask} onClose={() => setChat(false)}
                   onCite={(c) => (location.hash = `#/books/${docId}/read/${c.page}`)} />
      )}

      {open && (
        <SectionModal docId={docId} section={open} lessonTitle={lesson?.title ?? unit?.title ?? ""} speech={speech} onClose={() => setOpen(null)} onComplete={(score) => complete(open, score)} />
      )}
    </section>
  );
}

function currentSentence(text: string, at: number) {
  const re = /[^.!?؟\n]+[.!?؟]*/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (at < m.index + m[0].length) return { text: m[0].trim(), start: m.index + (m[0].length - m[0].trimStart().length) };
  }
  return null;
}
