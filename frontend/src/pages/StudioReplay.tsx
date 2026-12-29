import { useEffect, useMemo, useRef, useState } from "react";
import { getDocument, getEvents, getJob, getMedia, retryJob, type DocDetail, type Job, type JobEvent, type LessonScript, type DialogueScript, type Media, type Scene } from "../api";
import LessonBoard from "../components/LessonBoard";
import { ScriptView } from "./Media";
import { useDuration, useI18n, type MsgKey } from "../i18n";

// Recording 2: "PDF textbook -> lesson video", seven steps. ①-③ are the book's own understanding (already done),
// ④-⑦ replay the studio job's event log: writes the lesson (+ verifier score), makes the voice, makes the video, ready.
const ENGINE_STEP: Record<string, number> = { write: 3, verify: 3, plan: 3, voice: 4, render: 5 };
const DELAY: Record<string, number> = { pre: 1800, written: 2600, verified: 2600, planned: 900, scene_voiced: 450, scene_rendered: 300, step_started: 300, media_ready: 600 };

type View = { step: number; script: LessonScript | DialogueScript | null; score: number | null; fallback: boolean; scenes: Scene[]; voiced: Record<string, any>[]; rendered: Set<number>; finished: boolean };

function reduce(events: JobEvent[]): View {
  const v: View = { step: 0, script: null, score: null, fallback: false, scenes: [], voiced: [], rendered: new Set(), finished: false };
  for (const e of events) {
    if (e.kind === "pre") v.step = e.data.step;
    else if (e.kind === "step_started" && e.step) v.step = Math.max(v.step, ENGINE_STEP[e.step] ?? v.step);
    else if (e.kind === "written") v.script = e.data.script;
    else if (e.kind === "verified") [v.script, v.score, v.fallback] = [e.data.script, e.data.score, e.data.fallback];
    else if (e.kind === "planned") v.scenes = e.data.scenes;
    else if (e.kind === "scene_voiced") v.voiced.push(e.data);
    else if (e.kind === "scene_rendered") v.rendered.add(e.data.n);
    else if (e.kind === "job_finished") [v.finished, v.step] = [true, 6];
  }
  return v;
}

const PRE: JobEvent[] = [0, 1, 2].map((step) => ({ id: -3 + step, ts: 0, step: null, kind: "pre", data: { step } }));

export default function StudioReplay({ docId, mediaId }: { docId: string; mediaId: string }) {
  const { t, lang } = useI18n();
  const duration = useDuration();
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [media, setMedia] = useState<Media | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [events, setEvents] = useState<JobEvent[]>(PRE);
  const [cursor, setCursor] = useState(0);
  const [paused, setPaused] = useState(false);
  const lastId = useRef(0);

  // Follow the media's latest job: poll while it runs, then load the finished media (files, scenes).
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
      else getMedia(mediaId).then((m) => alive && setMedia(m));
    }
    getDocument(docId).then((d) => alive && setDoc(d));
    getMedia(mediaId).then((m) => {
      if (!alive) return;
      setMedia(m);
      if (m.job_id) tick(m.job_id);
    });
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [docId, mediaId]);

  useEffect(() => {
    if (paused || cursor >= events.length) return;
    const timer = setTimeout(() => setCursor((c) => c + 1), DELAY[events[cursor].kind] ?? 40);
    return () => clearTimeout(timer);
  }, [cursor, events, paused]);

  const view = useMemo(() => reduce(events.slice(0, cursor)), [events, cursor]);
  const running = job?.status === "queued" || job?.status === "running";
  const done = !running && cursor >= events.length && events.length > PRE.length;
  if (!doc || !media) return <p>{t("loading")}</p>;

  const isDialogue = media.kind === "dialogue";
  const steps: MsgKey[] = ["step_open", "step_read", "step_split", "step_write", "step_voice", isDialogue ? "step_mix" : "step_video", "step_ready"];
  const current = view.step;
  const scope = doc.outline.flatMap((u) => [u, ...u.lessons]).find((x) => x.id === media.scope_id);
  const scopePages = doc.pages.filter((p) => (scope ? p.page >= scope.start_page && p.page <= scope.end_page : p.page <= 6)).slice(0, 6);
  const num = (i: number) => (i + 1).toLocaleString(lang === "ar" ? "ar-EG" : "en");
  const next = () => {
    const i = events.findIndex((e, idx) => idx >= cursor && ((e.kind === "pre" && e.data.step > current) || (e.kind === "step_started" && (ENGINE_STEP[e.step ?? ""] ?? 0) > current)));
    setCursor(i === -1 ? events.length : i + 1);
  };
  const lastVoice = view.voiced[view.voiced.length - 1];

  return (
    <section className="replay">
      <div className="replay-bar">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <ol className="stepper">
          {steps.map((s, i) => (
            <li key={s} className={i < current || (done && i <= current) ? "done" : i === current ? "now" : ""}>
              <span className="num">{i < current || (done && i <= current) ? "✓" : num(i)}</span>
              {t(s)}
            </li>
          ))}
        </ol>
        <span className="muted small">{running ? t("live") : job?.duration_ms ? t("replayDone", { d: duration(job.duration_ms) }) : ""}</span>
      </div>

      {job?.status === "failed" && (
        <div className="card notice error">
          {t("jobFailed", { e: job.error ?? "" })}{" "}
          {media.scenes.some((s) => s.status === "failed") ? (
            <a className="btn" href={`#/books/${docId}/media/${mediaId}`}>{t("retryScene")}</a>
          ) : (
            <button className="btn" onClick={() => retryJob(job.id).then(() => location.reload())}>{t("retry")}</button>
          )}
        </div>
      )}

      <div className="stage">
        {current === 0 ? (
          <>
            <div className="thumb-grid">{doc.pages.map((p) => <div key={p.page} className="thumb open"><img src={p.thumb_url} alt={t("pageN", { n: p.label })} /></div>)}</div>
            <aside className="stage-side"><div className="big-count"><strong>{doc.page_count.toLocaleString(lang === "ar" ? "ar-EG" : "en")}</strong><span>{t("pagesEntered")}</span></div></aside>
          </>
        ) : current === 1 ? (
          <div className="stage-two">
            <div className="card identity">
              <span className="tag">{t("identified")}</span>
              <h2 dir="auto">{doc.title ?? doc.filename}</h2>
              {doc.title_alt && <p dir="auto">{doc.title_alt}</p>}
              <dl>
                <div><dt>{t("subject")}</dt><dd dir="auto">{lang === "ar" ? doc.subject_ar || doc.subject_en : doc.subject_en}</dd></div>
                <div><dt>{t("grade")}</dt><dd>{doc.grade ?? "—"}</dd></div>
                <div><dt>{t("part")}</dt><dd>{doc.part ?? "—"}</dd></div>
              </dl>
            </div>
            <ul className="feed grow">{doc.pages.filter((p) => p.summary).slice(2, 6).map((p) => <li key={p.page}><b>{t("pageN", { n: p.label })}</b><p dir="auto">{p.summary}</p></li>)}</ul>
          </div>
        ) : current === 2 ? (
          <div className="stage-board"><LessonBoard units={doc.outline} pages={doc.pages} /></div>
        ) : current === 3 ? (
          <div className="stage-two">
            <div className="mini-thumbs source-pages">{scopePages.map((p) => <img key={p.page} src={p.thumb_url} alt={t("pageN", { n: p.label })} />)}</div>
            <div className="grow">
              <h2 className="stage-title" dir="auto">{media.title}</h2>
              {view.script && ("turns" in view.script ? (
                <ol className="turns compact">{view.script.turns.map((x, i) => <li key={i} className={`turn sp-${x.speaker}`}><b>{t(x.speaker)}</b> <span dir="auto">{x.text}</span></li>)}</ol>
              ) : <ScriptView script={view.script} />)}
              {view.score != null && <p className="score big">{t("verifierScore", { s: view.score })}</p>}
              {view.fallback && <p className="muted small">{t("fallbackScript")}</p>}
            </div>
          </div>
        ) : current === 4 ? (
          <div className="voice-stage">
            <h2 className="stage-title">{t("voiceCaption")}</h2>
            {lastVoice && (
              <>
                <p className="big-count"><strong>{t("nOfM", { n: lastVoice.n + 1, m: lastVoice.of })}</strong></p>
                <div className="bars" aria-hidden>{Array.from({ length: 48 }, (_, i) => <span key={i} style={{ height: `${20 + ((lastVoice.narration.charCodeAt(i % lastVoice.narration.length) * (i + 3)) % 70)}%` }} />)}</div>
                <p className="voice-line" dir="auto">{isDialogue && <b>{t(lastVoice.speaker)}: </b>}{lastVoice.narration}</p>
                <p className="muted small">{duration(lastVoice.duration_ms)}{lastVoice.marks_estimated ? ` · ${t("estimatedTimes")}` : ""}</p>
              </>
            )}
          </div>
        ) : current === 5 ? (
          <div className="grow">
            <h2 className="stage-title">{isDialogue ? t("step_mix") : t("scenes")}</h2>
            <ol className="scene-grid">
              {view.scenes.map((s) => (
                <li key={s.n} className={`scene-card sc-${s.kind} ${view.rendered.has(s.n) || isDialogue ? "st-ready" : ""}`}>
                  <span className="kind-badge">{isDialogue ? t(s.speaker) : t(`scene_${s.kind}` as MsgKey)}</span>
                  <p dir="auto">{s.kind === "image" ? `${t("pageN", { n: s.data.page_label })} · ` : ""}{s.narration}</p>
                </li>
              ))}
            </ol>
          </div>
        ) : (
          <div className="grow ready-stage">
            <h2 className="stage-title">{isDialogue ? t("dialogueMade") : t("videoMade")}</h2>
            {!isDialogue && media.files["16:9"] && <video className="player a-16x9" controls src={media.files["16:9"]} />}
            {isDialogue && media.files.audio && <audio controls src={media.files.audio} />}
            <div className="row">
              <a className="btn primary" href={`#/books/${docId}/media/${mediaId}`}>{t("openMedia")}</a>
              <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
              <button className="btn ghost-red" onClick={() => setCursor(0)}>{t("fromStart")}</button>
            </div>
          </div>
        )}
      </div>

      <div className="replay-controls">
        <button className="btn ghost-red" onClick={() => setPaused((p) => !p)} disabled={done}>{paused ? t("resume") : t("pause")}</button>
        <button className="btn ghost-red" onClick={next} disabled={done}>{t("next")}</button>
      </div>
    </section>
  );
}
