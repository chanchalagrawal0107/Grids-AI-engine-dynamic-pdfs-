import { useEffect, useState } from "react";
import { buildKnowledge, getKnowledge, type DocDetail, type Knowledge } from "../api";
import { useDuration, useI18n, type MsgKey } from "../i18n";

const TONES = [["#9b2c2c", "#f9d3cd"], ["#2f5a88", "#d3e3f4"], ["#3b7a4b", "#d2ecd7"], ["#a8740f", "#fbe5a6"], ["#6b4fa0", "#e6dcf5"]];

/** A designed cover (colours and pattern derived from the title): no image model is involved. */
export function Cover({ title, subtitle }: { title: string; subtitle?: string }) {
  const h = [...title].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);
  const [ink, paper] = TONES[h % TONES.length];
  return (
    <div className="gen-cover" style={{ background: paper, color: ink, borderColor: ink }} aria-hidden>
      <svg viewBox="0 0 120 160" className="gen-cover-art">
        {Array.from({ length: 6 }, (_, i) => (
          <circle key={i} cx={(h >> i) % 120} cy={20 + ((h >> (i + 3)) % 120)} r={8 + ((h >> (i * 2)) % 22)} fill={ink} opacity={0.08 + (i % 3) * 0.05} />
        ))}
      </svg>
      <strong dir="auto">{title}</strong>
      {subtitle && <span dir="auto">{subtitle}</span>}
    </div>
  );
}

export function lastPage(docId: string): number | null {
  try {
    const v = localStorage.getItem(`lastPage:${docId}`);
    return v ? Number(v) : null;
  } catch {
    return null;
  }
}

// Recording 3, book home: the summary and every output with its counts.
export default function BookHome({ doc }: { doc: DocDetail }) {
  const { t } = useI18n();
  const duration = useDuration();
  const [k, setK] = useState<Knowledge | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    const load = () =>
      getKnowledge(doc.id).then((x) => {
        if (!alive) return;
        setK(x);
        if (x.job && (x.job.status === "queued" || x.job.status === "running")) timer = window.setTimeout(load, 2000);
      }, (e) => setError(String(e.message ?? e)));
    load();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [doc.id]);

  if (!k) return null;
  const building = k.job && (k.job.status === "queued" || k.job.status === "running");
  const built = k.counts.chapters > 0;
  const video = (k.media.lesson_video?.count ?? 0) + (k.media.book_video?.count ?? 0);
  const videoMs = (k.media.lesson_video?.duration_ms ?? 0) + (k.media.book_video?.duration_ms ?? 0);
  const build = () => buildKnowledge(doc.id).then(() => getKnowledge(doc.id).then(setK), (e) => setError(String(e.message ?? e)));

  return (
    <div className="card book-home">
      {k.summary && (
        <>
          <p className="home-summary" dir="auto">{k.summary.summary}</p>
          {k.summary.tags.length > 0 && <p className="chips">{k.summary.tags.map((tag) => <span key={tag} className="chip static" dir="auto">{tag}</span>)}</p>}
          {k.summary.generator !== "fallback" && <p className="muted small">{k.summary.review === "approved" ? t("teacherApproved") : t("aiMedia")}</p>}
        </>
      )}
      {error && <p className="notice error">{error}</p>}
      {built ? (
        <nav className="outputs-menu" aria-label={t("outputs")}>
          <a className="output-tile o-explain" href={`#/books/${doc.id}/explain`}>
            <b>📖 {t("explanation")}</b>
            <span>{t("chaptersN", { n: k.counts.chapters })} · {t("sectionsN", { n: k.counts.sections })}{k.counts.explainers ? ` · ${t("explainersN", { n: k.counts.explainers })}` : ""}</span>
          </a>
          <button className="output-tile o-watch" onClick={() => document.getElementById("studio")?.scrollIntoView({ behavior: "smooth" })}>
            <b>🎬 {t("watchListen")}</b>
            <span>
              {t("videosN", { n: video })}{videoMs ? ` · ${duration(videoMs)}` : ""} · {t("dialoguesN", { n: k.media.dialogue?.count ?? 0 })}
              {k.media.dialogue?.duration_ms ? ` · ${duration(k.media.dialogue.duration_ms)}` : ""}
            </span>
          </button>
          <a className="output-tile o-map" href={`#/books/${doc.id}/map`}>
            <b>🧠 {t("mindMap")}</b>
            <span>{t("ideasN", { n: k.counts.ideas })} · {t("relationsN", { n: k.counts.relations })}</span>
          </a>
          <a className="output-tile o-practice" href={`#/books/${doc.id}/practice`}>
            <b>✏️ {t("practice")}</b>
            <span>{t("questionsN", { n: k.counts.questions })}</span>
          </a>
          <a className="output-tile o-files" href={`#/books/${doc.id}/files`}>
            <b>🗂 {t("files")}</b>
            <span>{t("filesShort")}</span>
          </a>
          <a className="output-tile o-review" href={`#/books/${doc.id}/review`}>
            <b>✔ {t("review")}</b>
            <span>{t("toReviewN", { n: k.review.unreviewed })}</span>
          </a>
        </nav>
      ) : building ? (
        <p className="building">{t("buildingKnowledge")} {k.job?.step && <b>{t(`kstep_${k.job.step}` as MsgKey)}</b>}</p>
      ) : (
        <button className="btn primary" onClick={build}>{t("buildKnowledge")}</button>
      )}
      {built && building && <p className="muted small">{t("buildingKnowledge")} {k.job?.step && t(`kstep_${k.job.step}` as MsgKey)}</p>}
      {k.job?.status === "failed" && <p className="notice error">{t("jobFailed", { e: "" })} <button className="btn small" onClick={build}>{t("retry")}</button></p>}
    </div>
  );
}
