import { useEffect, useMemo, useState } from "react";
import { explainSection, type DialogueQ, type QuizQ, type Section } from "../api";
import { useI18n, type MsgKey } from "../i18n";
import { Karaoke, type Speech } from "../speech";
import Hala, { type Mood } from "./Hala";

type Say = (text: string, opts?: { mood?: Mood; onEnd?: () => void }) => void;
type Props = { section: Section; speech: Speech; say: Say; onDone: (score: number | null) => void };

export const KIND_ICON: Record<string, string> = { dialogue: "💬", video: "▶", listen: "🔊", game: "🔗", quiz: "★" };

function spoken(speech: Speech, text: string) {
  return speech.state.text === text && speech.state.speaking ? speech.state.charIndex : -1;
}

// ---------------------------------------------------------------- video: narrated slides over the book crop

function VideoActivity({ section, speech, say, onDone }: Props) {
  const slides = section.content?.slides ?? [];
  const [i, setI] = useState(0);
  const slide = slides[i];
  useEffect(() => {
    if (!slide) return;
    say(slide.narration, { onEnd: () => (i + 1 < slides.length ? setTimeout(() => setI(i + 1), 500) : onDone(null)) });
  }, [i]);
  if (!slide) return null;
  return (
    <div className="video">
      <div className="video-frame">
        <img src={section.crop_url} alt="" />
        <span className="chip-label" dir="auto">{slide.label}</span>
      </div>
      <div className="video-caption">
        <Hala mood={speech.state.speaking ? "talking" : "neutral"} size={52} />
        <p>
          <Karaoke text={slide.narration} charIndex={spoken(speech, slide.narration)} />
        </p>
      </div>
      <div className="dots">{slides.map((_, k) => <span key={k} className={k === i ? "on" : k < i ? "done" : ""} />)}</div>
    </div>
  );
}

// ---------------------------------------------------------------- listen: the book's own text, read aloud

function ListenActivity({ section, speech, say, onDone }: Props) {
  const { t } = useI18n();
  const text = section.content?.text ?? "";
  useEffect(() => say(text, { onEnd: () => onDone(null) }), []);
  return (
    <div className="listen">
      <p className="listen-text">
        <Karaoke text={text} charIndex={spoken(speech, text)} />
      </p>
      <button className="btn" onClick={() => onDone(null)}>
        {t("done")}
      </button>
    </div>
  );
}

// ---------------------------------------------------------------- dialogue: open questions with an idea to start

function DialogueActivity({ section, say, onDone }: Props) {
  const { t } = useI18n();
  const qs = (section.content?.questions ?? []) as DialogueQ[];
  const [i, setI] = useState(0);
  const [showIdea, setShowIdea] = useState(false);
  const q = qs[i];
  useEffect(() => q && say(q.question, { mood: "thinking" }), [i]);
  if (!q) return null;
  return (
    <div className="dialogue">
      <p className="question" dir="auto">{q.question}</p>
      {showIdea && q.idea && (
        <p className="idea" dir="auto">
          💡 {q.idea} <span className="ai-tag">{t("aiSuggested")}</span>
        </p>
      )}
      <div className="row">
        {q.idea && !showIdea && (
          <button className="btn" onClick={() => (setShowIdea(true), say(q.idea!, { mood: "talking" }))}>
            {t("showIdea")}
          </button>
        )}
        <button className="btn primary" onClick={() => (i + 1 < qs.length ? (setI(i + 1), setShowIdea(false)) : onDone(null))}>
          {i + 1 < qs.length ? t("next") : t("done")}
        </button>
      </div>
      <div className="dots">{qs.map((_, k) => <span key={k} className={k === i ? "on" : k < i ? "done" : ""} />)}</div>
    </div>
  );
}

// ---------------------------------------------------------------- game: match each item with its pair

function seeded(n: number, seed: string): number[] {
  let h = [...seed].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);
  const order = [...Array(n).keys()];
  for (let i = n - 1; i > 0; i--) {
    h = (h * 1103515245 + 12345) >>> 0;
    const j = h % (i + 1);
    [order[i], order[j]] = [order[j], order[i]];
  }
  if (n > 1 && order.every((v, k) => v === k)) order.reverse();  // never start already solved
  return order;
}

function GameActivity({ section, say, onDone }: Props) {
  const { t } = useI18n();
  const pairs = section.content?.pairs ?? [];
  const order = useMemo(() => seeded(pairs.length, section.id), [section.id]);
  const [pick, setPick] = useState<number | null>(null);
  const [matched, setMatched] = useState<Set<number>>(new Set());
  const [wrong, setWrong] = useState<number | null>(null);
  const [mistakes, setMistakes] = useState(0);
  const cols = section.content?.columns ?? [];
  useEffect(() => say(t("matchEach", { a: cols[0] ?? "", b: cols[1] ?? "" })), []);
  const finished = matched.size === pairs.length;

  function choose(right: number) {
    if (pick === null || matched.has(right)) return;
    if (right === pick) {
      const next = new Set(matched).add(right);
      setMatched(next);
      if (next.size === pairs.length) say(t("praise"), { mood: "happy" });
    } else {
      setMistakes((m) => m + 1);
      setWrong(right);
      setTimeout(() => setWrong(null), 500);
    }
    setPick(null);
  }

  return (
    <div className="game">
      <div className="game-cols">
        <div>
          {pairs.map((p, k) => (
            <button key={k} className={`tile ${matched.has(k) ? "ok" : pick === k ? "picked" : ""}`} disabled={matched.has(k)} onClick={() => setPick(k)} dir="auto">
              {p.left}
            </button>
          ))}
        </div>
        <div>
          {order.map((k) => (
            <button key={k} className={`tile wide ${matched.has(k) ? "ok" : wrong === k ? "bad" : ""}`} disabled={matched.has(k)} onClick={() => choose(k)} dir="auto">
              {pairs[k].right}
            </button>
          ))}
        </div>
      </div>
      {finished && (
        <button className="btn primary" onClick={() => onDone(pairs.length / (pairs.length + mistakes))}>
          {t("next")}
        </button>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- quiz: multiple choice with explanation and stars

function QuizActivity({ section, say, onDone }: Props) {
  const { t } = useI18n();
  const qs = (section.content?.questions ?? []) as QuizQ[];
  const [i, setI] = useState(0);
  const [wrong, setWrong] = useState<Set<number>>(new Set());
  const [answered, setAnswered] = useState(false);
  const [firstTry, setFirstTry] = useState(0);
  const [end, setEnd] = useState(false);
  const q = qs[i];
  useEffect(() => q && say(q.question), [i]);

  function choose(k: number) {
    if (answered || wrong.has(k)) return;
    if (k === q.answer) {
      setAnswered(true);
      if (!wrong.size) setFirstTry((n) => n + 1);
      say([t("praise"), q.explanation].filter(Boolean).join(" "), { mood: "happy" });
    } else {
      setWrong(new Set(wrong).add(k));
      say(t("tryAgain"), { mood: "thinking" });
    }
  }

  if (end) {
    const stars = Math.round((3 * firstTry) / qs.length);
    return (
      <div className="quiz-end">
        <div className="stars big">{[0, 1, 2].map((k) => <span key={k} className={k < stars ? "on" : ""}>★</span>)}</div>
        <p>{t("finishedXofN", { x: firstTry, n: qs.length })}</p>
        <button className="btn primary" onClick={() => onDone(firstTry / qs.length)}>{t("next")}</button>
      </div>
    );
  }
  if (!q) return null;
  return (
    <div className="quiz">
      <p className="question" dir="auto">{q.question}</p>
      <div className="options">
        {q.options.map((o, k) => (
          <button key={k} className={`tile ${answered && k === q.answer ? "ok" : wrong.has(k) || (answered && k !== q.answer) ? "dim" : ""}`} onClick={() => choose(k)} dir="auto">
            {o}
          </button>
        ))}
      </div>
      {answered && (
        <button className="btn primary" onClick={() => (i + 1 < qs.length ? (setI(i + 1), setWrong(new Set()), setAnswered(false)) : setEnd(true))}>
          {t("next")}
        </button>
      )}
      <div className="dots">{qs.map((_, k) => <span key={k} className={k === i ? "on" : k < i ? "done" : ""} />)}</div>
    </div>
  );
}

const BODY = { video: VideoActivity, listen: ListenActivity, dialogue: DialogueActivity, game: GameActivity, quiz: QuizActivity };

// ---------------------------------------------------------------- the pop-up shared by all activities

export default function SectionModal({ docId, section, lessonTitle, speech, onClose, onComplete }: {
  docId: string; section: Section; lessonTitle: string; speech: Speech; onClose: () => void; onComplete: (score: number | null) => void;
}) {
  const { t } = useI18n();
  const [bubble, setBubble] = useState(section.title);
  const [mood, setMood] = useState<Mood>("neutral");
  const [explaining, setExplaining] = useState(false);
  const lang = section.lang ?? "en";
  const say: Say = (text, opts = {}) => {
    setBubble(text);
    setMood(opts.mood ?? "neutral");
    speech.speak(text, lang, { onEnd: opts.onEnd });
  };
  const close = () => (speech.stop(), onClose());
  const Body = BODY[section.kind];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  async function explain() {
    setExplaining(true);
    try {
      const r = await explainSection(docId, section.id);
      say(r.explanation, { mood: "talking" });
    } catch {
      setBubble(t("explainFailed"));
    } finally {
      setExplaining(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && close()}>
      <div className="modal card" role="dialog" aria-modal="true" aria-label={section.title}>
        <div className="modal-head">
          <button className="round-btn" onClick={close} aria-label={t("back")}>‹</button>
          <div className="grow">
            <span className={`kind-badge k-${section.kind}`}>{KIND_ICON[section.kind]} {t(`kind_${section.kind}` as MsgKey)}</span>
            <h2 dir="auto">{section.title}</h2>
            <p className="muted small" dir="auto">{lessonTitle}</p>
          </div>
          <button className="btn didnt" onClick={explain} disabled={explaining}>
            {explaining ? "…" : t("didntUnderstand")}
          </button>
        </div>
        <div className="hala-row">
          <Hala mood={speech.state.speaking ? "talking" : mood} size={76} />
          <div className="bubble">
            <p>
              <Karaoke text={bubble} charIndex={spoken(speech, bubble)} />
            </p>
            <button className="speaker" onClick={() => speech.speak(bubble, lang)} aria-label={t("listenAgain")}>🔊</button>
          </div>
        </div>
        {speech.state.voiceMissing && <p className="muted small">{t("noVoice")}</p>}
        <Body section={section} speech={speech} say={say} onDone={onComplete} />
        {section.ai_generated && <p className="muted small ai-note">{t("aiNote")}</p>}
      </div>
    </div>
  );
}
