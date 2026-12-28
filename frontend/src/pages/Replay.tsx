import { useEffect, useMemo, useRef, useState } from "react";
import { getDocument, getEvents, getJob, retryJob, type DocDetail, type Job, type JobEvent, type Unit } from "../api";
import LessonBoard from "../components/LessonBoard";
import { useDuration, useI18n, type MsgKey } from "../i18n";

// The engine's work, step by step (Recordings 1 & 2, steps 1-3), rebuilt from the job's event log.
const STEPS: { key: MsgKey; engine: string[] }[] = [
  { key: "step_open", engine: ["open"] },
  { key: "step_read", engine: ["read", "identify"] },
  { key: "step_segment", engine: ["segment", "index"] },
];
const visualStep = (engineStep: string | null) => Math.max(0, STEPS.findIndex((s) => engineStep && s.engine.includes(engineStep)));
const DELAY: Record<string, number> = { page_opened: 70, page_read: 550, page_flagged: 550, identified: 1800, segmented: 2600, step_started: 450 };

type View = {
  total: number;
  opened: Set<number>;
  read: Map<number, { label: string; summary: string }>;
  flagged: Map<number, { label: string; reason: string }>;
  identity: Record<string, any> | null;
  units: Unit[] | null;
  lessons: number;
  step: string | null;
  finished: boolean;
};

function reduce(events: JobEvent[]): View {
  const v: View = { total: 0, opened: new Set(), read: new Map(), flagged: new Map(), identity: null, units: null, lessons: 0, step: null, finished: false };
  for (const e of events) {
    if (e.kind === "step_started") v.step = e.step;
    else if (e.kind === "pages_total") v.total = e.data.count;
    else if (e.kind === "page_opened") v.opened.add(e.data.page);
    else if (e.kind === "page_read") v.read.set(e.data.page, e.data as any);
    else if (e.kind === "page_flagged") v.flagged.set(e.data.page, e.data as any);
    else if (e.kind === "identified") v.identity = e.data;
    else if (e.kind === "segmented") [v.units, v.lessons] = [e.data.units, e.data.lessons];
    else if (e.kind === "job_finished") v.finished = true;
  }
  return v;
}

export default function Replay({ docId }: { docId: string }) {
  const { t, lang } = useI18n();
  const duration = useDuration();
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [cursor, setCursor] = useState(0);
  const [paused, setPaused] = useState(false);
  const lastId = useRef(0);

  // Load the document, then follow its newest job: poll while it runs, stop once it has finished.
  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    async function tick(jobId: string) {
      const [j, evs] = await Promise.all([getJob(jobId), getEvents(jobId, lastId.current)]);
      if (!alive) return;
      if (evs.length) {
        lastId.current = evs[evs.length - 1].id;
        setEvents((old) => [...old, ...evs]);
      }
      setJob(j);
      if (j.status === "queued" || j.status === "running") timer = window.setTimeout(() => tick(jobId), 1500);
      else getDocument(docId).then((d) => alive && setDoc(d));
    }
    getDocument(docId).then((d) => {
      if (!alive) return;
      setDoc(d);
      if (d.job) tick(d.job.id);
    });
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [docId]);

  // Thumbnails appear once pages are extracted; refresh the page list during a live run.
  const openedCount = useMemo(() => events.filter((e) => e.kind === "page_opened").length, [events]);
  useEffect(() => {
    if (doc && openedCount && doc.pages.length < openedCount) getDocument(docId).then(setDoc);
  }, [openedCount]);

  // Playback: step through events with short, kind-specific delays (much faster than the real run).
  useEffect(() => {
    if (paused || cursor >= events.length) return;
    const timer = setTimeout(() => setCursor((c) => c + 1), DELAY[events[cursor].kind] ?? 40);
    return () => clearTimeout(timer);
  }, [cursor, events, paused]);

  const view = useMemo(() => reduce(events.slice(0, cursor)), [events, cursor]);
  const current = visualStep(view.step);
  const running = job?.status === "queued" || job?.status === "running";
  const done = !running && cursor >= events.length && events.length > 0;

  function next() {
    const i = events.findIndex((e, idx) => idx >= cursor && e.kind === "step_started" && visualStep(e.step) > current);
    setCursor(i === -1 ? events.length : i + 1);
  }

  if (!doc) return <p>{t("loading")}</p>;
  const pages = doc.pages;
  const total = view.total || doc.page_count;
  const label = (n: number) => pages.find((p) => p.page === n)?.label ?? String(n);
  const feed = [...view.read.entries()].slice(-4).reverse();

  return (
    <section className="replay">
      <div className="replay-bar">
        <a className="btn ghost-red" href={`#/books/${docId}`}>
          {t("back")}
        </a>
        <ol className="stepper">
          {STEPS.map((s, i) => (
            <li key={s.key} className={i < current || (done && i <= current) ? "done" : i === current ? "now" : ""}>
              <span className="num">{i < current || (done && i <= current) ? "✓" : (i + 1).toLocaleString(lang === "ar" ? "ar-EG" : "en")}</span>
              {t(s.key)}
            </li>
          ))}
        </ol>
        <span className="muted small">{running ? t("live") : job?.duration_ms ? t("replayDone", { d: duration(job.duration_ms) }) : ""}</span>
      </div>

      {job?.status === "failed" && (
        <div className="card notice error">
          {t("jobFailed", { e: job.error ?? "" })}{" "}
          <button className="btn" onClick={() => retryJob(job.id).then(() => location.reload())}>
            {t("retry")}
          </button>
        </div>
      )}

      <div className="stage">
        {current < 2 || !view.units ? (  /* keep the pages visible until the lesson split arrives */
          <>
            <div className="thumb-grid" aria-label={t("pages")}>
              {Array.from({ length: total }, (_, i) => i + 1).map((n) => {
                const p = pages.find((x) => x.page === n);
                const cls = view.flagged.has(n) ? "flag" : view.read.has(n) ? "read" : view.opened.has(n) ? "open" : "ghost";
                return <div key={n} className={`thumb ${cls}`}>{p && view.opened.has(n) && <img src={p.thumb_url} alt={t("pageN", { n: p.label })} />}</div>;
              })}
            </div>
            <aside className="stage-side">
              {current === 2 ? (
                <p className="caption">{t("step_segment")}…</p>
              ) : current === 0 ? (
                <div className="big-count">
                  <strong>{view.opened.size.toLocaleString(lang === "ar" ? "ar-EG" : "en")}</strong>
                  <span>{t("pagesEntered")}</span>
                </div>
              ) : (
                <>
                  {view.identity && (
                    <div className="card identity">
                      <span className="tag">{t("identified")}</span>
                      <h2 dir="auto">{view.identity.title}</h2>
                      {view.identity.title_alt && <p dir="auto">{view.identity.title_alt}</p>}
                      <dl>
                        <div><dt>{t("subject")}</dt><dd dir="auto">{lang === "ar" ? view.identity.subject_ar || view.identity.subject_en : view.identity.subject_en}</dd></div>
                        <div><dt>{t("grade")}</dt><dd>{view.identity.grade ?? "—"}</dd></div>
                        <div><dt>{t("part")}</dt><dd>{view.identity.part ?? "—"}</dd></div>
                      </dl>
                    </div>
                  )}
                  <ul className="feed">
                    {[...view.flagged.entries()].slice(-1).map(([n, f]) => (
                      <li key={`f${n}`} className="flagged">
                        <b>{t("pageN", { n: label(n) })}</b> {t(f.reason === "summary_failed" ? "summaryFailed" : "scannedFlag")}
                      </li>
                    ))}
                    {feed.map(([n, r]) => (
                      <li key={n}>
                        <b>{t("pageN", { n: r.label })}</b>
                        <p dir="auto">{r.summary}</p>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </aside>
          </>
        ) : (
          <div className="stage-board">
            {view.units && <LessonBoard units={view.units} pages={pages} />}
            {view.units && (
              <p className="caption">
                <b>{t("lessonsInUnits", { l: view.lessons, u: view.units.length })}</b> {t("boardHint")}
              </p>
            )}
          </div>
        )}
      </div>

      <div className="replay-controls">
        {done && (
          <a className="btn primary" href={`#/books/${docId}`}>
            {t("openBook")}
          </a>
        )}
        <button className="btn ghost-red" onClick={() => setPaused((p) => !p)} disabled={done}>
          {paused ? t("resume") : t("pause")}
        </button>
        <button className="btn ghost-red" onClick={next} disabled={done}>
          {t("next")}
        </button>
      </div>
    </section>
  );
}
