import { useEffect, useRef, useState } from "react";
import { getMedia, renderAspect, retryScene, type Aspect, type LessonScript, type Media, type Scene } from "../api";
import Hala from "../components/Hala";
import { useDuration, useI18n, type MsgKey } from "../i18n";
import { Karaoke } from "../speech";

const ASPECTS: Aspect[] = ["16:9", "9:16", "1:1"];

/** Character offset of the word being spoken `ms` into a scene. */
function wordAt(scene: Scene | undefined, ms: number) {
  let ci = -1;
  for (const m of scene?.marks ?? []) {
    if (m.start_ms > ms) break;
    ci = m.char_start;
  }
  return ci;
}

function download(name: string, text: string, type = "application/json") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

export default function MediaPage({ docId, mediaId }: { docId: string; mediaId: string }) {
  const { t } = useI18n();
  const duration = useDuration();
  const [m, setM] = useState<Media | null>(null);
  const [error, setError] = useState("");
  const [aspect, setAspect] = useState<Aspect>("16:9");
  const video = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    getMedia(mediaId).then(setM, (e) => setError(String(e.message ?? e)));
  }, [mediaId]);

  if (error) return <p className="card notice error">{error}</p>;
  if (!m) return <p>{t("loading")}</p>;
  const replay = `#/books/${docId}/media/${mediaId}/replay`;
  if (m.status === "queued" || m.status === "running") {
    location.hash = replay;
    return null;
  }
  const isVideo = m.kind !== "dialogue";
  const retry = (n: number) => retryScene(m.id, n).then(() => (location.hash = replay), (e) => setError(String(e.message ?? e)));

  return (
    <section className="media-page">
      <div className="card media-head">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <div className="grow">
          <h1 dir="auto">{m.title}</h1>
          <p className="facts">
            <span className="badge">{t(`media_${m.kind}` as MsgKey)}</span>
            <span>{m.lang === "ar" ? "العربية" : "English"}</span>
            {m.duration_ms && <span>{duration(m.duration_ms)}</span>}
            <span className={`badge mst-${m.status}`}>{t(`mstatus_${m.status}` as MsgKey)}</span>
          </p>
          {m.score != null && <p className="score">{t("verifierScore", { s: m.score })}</p>}
          {m.verify?.fallback && <p className="muted small">{t("fallbackScript")}</p>}
          <p className="muted small">{t("aiMedia")}</p>
        </div>
        <a className="btn" href={replay}>{t("watchMaking")}</a>
      </div>

      {isVideo ? (
        <div className="card">
          <div className="row aspect-tabs" role="tablist">
            {ASPECTS.map((a) =>
              m.files[a] ? (
                <button key={a} role="tab" aria-selected={a === aspect} className={`btn small ${a === aspect ? "primary" : ""}`} onClick={() => setAspect(a)}>{a}</button>
              ) : m.status === "ready" ? (
                <button key={a} className="btn small ghost-red" onClick={() => renderAspect(m.id, a).then(() => (location.hash = replay))}>{t("makeAspect", { a })}</button>
              ) : null,
            )}
          </div>
          {m.files[aspect] && (
            <video key={aspect} ref={video} className={`player a-${aspect.replace(":", "x")}`} controls preload="metadata" src={m.files[aspect]}>
              {m.files.vtt && <track kind="captions" src={m.files.vtt} srcLang={m.lang} label={m.lang === "ar" ? "العربية" : "English"} />}
            </video>
          )}
        </div>
      ) : (
        m.files.audio && <DialoguePlayer m={m} />
      )}

      <div className="card">
        <h2>{isVideo ? t("scenes") : t("transcript")}</h2>
        {isVideo && (
          <ol className="scene-grid">
            {m.scenes.map((s) => (
              <li key={s.n} className={`scene-card sc-${s.kind} st-${s.status}`}>
                <button className="scene-seek" onClick={() => video.current && s.start_ms != null && ((video.current.currentTime = s.start_ms / 1000), video.current.play())}>
                  <span className="kind-badge">{t(`scene_${s.kind}` as MsgKey)}</span>
                  <p dir="auto">{s.narration}</p>
                </button>
                {s.status === "failed" && (
                  <div>
                    <p className="notice error small">{s.error}</p>
                    <button className="btn small" onClick={() => retry(s.n)}>{t("retryScene")}</button>
                  </div>
                )}
              </li>
            ))}
          </ol>
        )}
        {!isVideo && m.status === "failed" && m.scenes.filter((s) => s.status === "failed").map((s) => (
          <p key={s.n} className="notice error small">#{s.n + 1} {s.error} <button className="btn small" onClick={() => retry(s.n)}>{t("retryScene")}</button></p>
        ))}
        {isVideo && m.script && <ScriptView script={m.script as LessonScript} />}
      </div>

      <div className="card">
        <h2>{t("files")}</h2>
        <div className="row">
          {ASPECTS.filter((a) => m.files[a]).map((a) => <a key={a} className="btn small" href={m.files[a]} download>MP4 {a}</a>)}
          {m.files.srt && <a className="btn small" href={m.files.srt} download>SRT</a>}
          {m.files.vtt && <a className="btn small" href={m.files.vtt} download>VTT</a>}
          {m.files.audio && <a className="btn small" href={m.files.audio} download>MP3</a>}
          {!isVideo && (
            <button className="btn small" onClick={() => download("transcript.txt", m.scenes.map((s) => `${t(s.speaker)}: ${s.narration}`).join("\n\n"), "text/plain")}>
              {t("transcript")} (.txt)
            </button>
          )}
          <button className="btn small" onClick={() => download(`${m.kind}-${m.id}.json`, JSON.stringify(m, null, 2))}>{t("projectJson")}</button>
        </div>
      </div>
    </section>
  );
}

export function ScriptView({ script }: { script: LessonScript }) {
  const { t } = useI18n();
  return (
    <div className="script-view">
      <h3>{t("whatEngineWrote")}</h3>
      <ol className="key-points">{script.key_points.map((k, i) => <li key={i} dir="auto">{k}</li>)}</ol>
      {script.words.length > 0 && (
        <>
          <h3>{t("lessonWords")}</h3>
          <p className="chips">{script.words.map((w) => <span key={w.term} className="chip" title={w.meaning} dir="auto">{w.term}</span>)}</p>
        </>
      )}
      {script.questions.length > 0 && (
        <>
          <h3>{t("questionsLabel")}</h3>
          <ul>{script.questions.map((q, i) => <li key={i} dir="auto">{q.question} <b>→ {q.options[q.answer]}</b></li>)}</ul>
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- two-voice dialogue (Recording 3: waveform, transcript, subtitle bar)

function Avatar({ speaker, talking }: { speaker: "hala" | "zaid"; talking: boolean }) {
  const { t } = useI18n();
  return speaker === "hala" ? <Hala mood={talking ? "talking" : "neutral"} size={44} /> : <span className={`zaid-avatar ${talking ? "on" : ""}`} aria-label={t("zaid")}>{t("zaid")[0]}</span>;
}

function DialoguePlayer({ m }: { m: Media }) {
  const { t } = useI18n();
  const audio = useRef<HTMLAudioElement>(null);
  const [now, setNow] = useState(0);
  const [playing, setPlaying] = useState(false);
  const total = m.outputs.duration_ms ?? 1;
  const peaks = m.outputs.audio?.peaks ?? [];

  useEffect(() => {
    let raf = 0;
    const tick = () => {
      if (audio.current) setNow(audio.current.currentTime * 1000);
      raf = requestAnimationFrame(tick);
    };
    if (playing) raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing]);

  const cur = [...m.scenes].reverse().find((s) => s.start_ms != null && s.start_ms <= now);
  const inTurn = cur && cur.start_ms != null && now <= cur.start_ms + (cur.duration_ms ?? 0);
  const seek = (ms: number) => audio.current && (audio.current.currentTime = ms / 1000);
  const toggle = () => (audio.current?.paused ? audio.current.play() : audio.current?.pause());

  return (
    <div className="card dialogue-player">
      <audio ref={audio} src={m.files.audio} onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} />
      <div className="row">
        <button className="btn primary" onClick={toggle}>{playing ? t("pause") : t("play")}</button>
        <svg className="waveform" viewBox={`0 0 ${peaks.length} 40`} preserveAspectRatio="none" role="slider" aria-label={t("transcript")}
             aria-valuemin={0} aria-valuemax={total} aria-valuenow={Math.round(now)} tabIndex={0}
             onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); const x = (e.clientX - r.left) / r.width; seek((document.documentElement.dir === "rtl" ? 1 - x : x) * total); }}
             onKeyDown={(e) => e.key === "ArrowRight" ? seek(now + 5000) : e.key === "ArrowLeft" && seek(Math.max(0, now - 5000))}>
          {peaks.map((p, i) => (
            <rect key={i} x={i} y={20 - Math.max(1, p * 19)} width={0.7} height={Math.max(2, p * 38)} className={i / peaks.length <= now / total ? "played" : ""} />
          ))}
        </svg>
      </div>
      <ol className="turns">
        {m.scenes.map((s) => {
          const on = cur?.n === s.n && inTurn;
          return (
            <li key={s.n} className={`turn sp-${s.speaker} ${on ? "on" : ""}`} onClick={() => s.start_ms != null && (seek(s.start_ms), audio.current?.play())}>
              <Avatar speaker={s.speaker} talking={Boolean(on && playing)} />
              <div>
                <b>{t(s.speaker)}</b>
                <p dir="auto">{on ? <Karaoke text={s.narration} charIndex={wordAt(s, now - (s.start_ms ?? 0))} /> : s.narration}</p>
                {m.verify?.flagged_turns?.includes(s.n) && <span className="ai-tag">{t("flaggedTurn")}</span>}
              </div>
            </li>
          );
        })}
      </ol>
      {playing && cur && inTurn && (
        <div className="subtitle-bar">
          <Avatar speaker={cur.speaker} talking />
          <b>{t(cur.speaker)}:</b>
          <p dir="auto"><Karaoke text={cur.narration} charIndex={wordAt(cur, now - (cur.start_ms ?? 0))} /></p>
        </div>
      )}
    </div>
  );
}
