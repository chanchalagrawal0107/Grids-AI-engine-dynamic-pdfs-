import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, tts, type TtsAsset } from "./api";

// Narration. Hala's server voice first (POST /v1/tts: audio + a time for every word, generated on first play and
// cached, Recording 1 R1-15). Long text is cut at sentence ends so playback starts after the first piece; the next
// piece is fetched while the current one plays. When the server has no voice, the device's voices (Web Speech API)
// are used, with boundary events or a paced estimate for the highlight.
export type SpeechState = {
  text: string;
  charIndex: number;
  speaking: boolean;
  paused: boolean;
  voiceMissing: boolean; // device voice path and the device has no voice for the language
  preparing: boolean; // waiting for the first piece of server audio
  recorded: boolean; // some audio was generated just now (first play), not reused
  model: string | null; // server voice model, e.g. "piper/local" (local fallback voice)
};

const IDLE: SpeechState = { text: "", charIndex: -1, speaking: false, paused: false, voiceMissing: false, preparing: false, recorded: false, model: null };
const MAX_PIECE = 420;
let serverVoice: boolean | undefined; // false once the server reports it has no voice: use device voices for the session
const assets = new Map<string, Promise<TtsAsset>>();

function fetchAsset(text: string, lang: string) {
  const key = `${lang}|${text}`;
  if (!assets.has(key)) assets.set(key, tts(text, lang).catch((e) => (assets.delete(key), Promise.reject(e))));
  return assets.get(key)!;
}

/** Sentence-aligned pieces of at most ~MAX_PIECE characters, with their offset in the full text. */
function pieces(text: string) {
  const out: { start: number; text: string }[] = [];
  let cur: { start: number; text: string } | null = null;
  for (const m of text.matchAll(/[^.!?؟\n]+[.!?؟\n]*\s*|[.!?؟\n]+\s*/g)) {
    if (cur && cur.text.length + m[0].length > MAX_PIECE) (out.push(cur), (cur = null));
    cur = cur ? { start: cur.start, text: cur.text + m[0] } : { start: m.index ?? 0, text: m[0] };
  }
  if (cur) out.push(cur);
  return out.filter((p) => p.text.trim());
}

/** Server marks index the whitespace-normalised text; map them back to offsets in the original text. */
function markMapper(piece: { start: number; text: string }) {
  const tokens = [...piece.text.matchAll(/\S+/g)];
  const norm: number[] = [];
  let pos = 0;
  for (const t of tokens) (norm.push(pos), (pos += t[0].length + 1));
  return (c: number) => {
    let k = 0;
    while (k + 1 < norm.length && norm[k + 1] <= c) k++;
    return piece.start + (tokens[k]?.index ?? 0);
  };
}

const squash = (s: string) => s.replace(/\s+/g, " ").trim();

function voiceFor(lang: string): SpeechSynthesisVoice | undefined {
  if (!("speechSynthesis" in window)) return undefined;
  return speechSynthesis.getVoices().find((v) => v.lang.toLowerCase().startsWith(lang));
}

export function useSpeech() {
  const [state, setState] = useState<SpeechState>(IDLE);
  const timer = useRef<number | undefined>(undefined);
  const raf = useRef(0);
  const audio = useRef<HTMLAudioElement | null>(null);
  const gotBoundary = useRef(false);
  const run = useRef(0);
  const paused = useRef(false);

  const clearTimer = () => window.clearInterval(timer.current);

  const stop = useCallback(() => {
    run.current++;
    clearTimer();
    cancelAnimationFrame(raf.current);
    audio.current?.pause();
    audio.current = null;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    setState(IDLE);
  }, []);

  useEffect(() => stop, [stop]);

  const speak = useCallback((text: string, lang: string, opts: { rate?: number; onEnd?: () => void } = {}) => {
    stop();
    const id = ++run.current;
    const rate = opts.rate ?? 1;
    paused.current = false;
    const live = () => run.current === id;
    const finish = () => {
      if (!live()) return;
      clearTimer();
      cancelAnimationFrame(raf.current);
      setState((s) => ({ ...s, speaking: false, paused: false, charIndex: -1, preparing: false }));
      opts.onEnd?.();
    };

    // ---------------------------------------------------------------- device voices (fallback)
    const device = () => {
      const voice = voiceFor(lang);
      gotBoundary.current = false;
      setState({ ...IDLE, text, charIndex: 0, speaking: true, voiceMissing: !voice });
      const pace = () => {
        const words = [...text.matchAll(/\S+/g)].map((m) => m.index ?? 0);
        let i = 0;
        const ms = (420 * (lang === "ar" ? 1.15 : 1)) / rate;
        timer.current = window.setInterval(() => {
          if (!live()) return clearTimer();
          if (paused.current) return;
          setState((s) => ({ ...s, charIndex: words[i] ?? s.charIndex }));
          if (++i > words.length && !voice) finish();
        }, ms);
      };
      if (!voice || !("speechSynthesis" in window)) return pace();
      const u = new SpeechSynthesisUtterance(text);
      u.voice = voice;
      u.lang = voice.lang;
      u.rate = rate;
      u.onboundary = (e) => {
        if (e.name !== "word" || !live()) return;
        if (!gotBoundary.current) clearTimer();
        gotBoundary.current = true;
        setState((s) => ({ ...s, charIndex: e.charIndex }));
      };
      u.onend = finish;
      u.onerror = finish;
      speechSynthesis.speak(u);
      window.setTimeout(() => live() && !gotBoundary.current && pace(), 700);
    };

    // ---------------------------------------------------------------- Hala's server voice
    const play = (asset: TtsAsset, map: (c: number) => number) =>
      new Promise<void>((resolve, reject) => {
        const a = new Audio(asset.url);
        audio.current = a;
        a.playbackRate = rate;
        const tick = () => {
          if (!live()) return;
          const t = a.currentTime * 1000;
          let ci = -1;
          for (const m of asset.marks) {
            if (m.start_ms > t) break;
            ci = map(m.char_start);
          }
          setState((s) => (s.charIndex === ci ? s : { ...s, charIndex: ci }));
          raf.current = requestAnimationFrame(tick);
        };
        a.onended = () => (cancelAnimationFrame(raf.current), resolve());
        a.onerror = () => reject(new Error("audio"));
        a.play().then(() => (raf.current = requestAnimationFrame(tick)), reject);
      });

    const ps = pieces(text);
    if (serverVoice === false || !ps.length) return device();
    setState({ ...IDLE, text, speaking: true, preparing: true });
    (async () => {
      for (let i = 0; i < ps.length; i++) {
        let asset: TtsAsset;
        try {
          asset = await fetchAsset(squash(ps[i].text), lang);
          serverVoice = true;
        } catch (e) {
          if (e instanceof ApiError && e.status === 422) serverVoice = false; // no voice configured on the server
          if (!live()) return;
          if (i === 0) return device();
          return finish();
        }
        if (i + 1 < ps.length) fetchAsset(squash(ps[i + 1].text), lang).catch(() => undefined); // prefetch the next piece
        if (!live()) return;
        setState((s) => ({ ...s, preparing: false, recorded: s.recorded || !asset.cached, model: asset.model }));
        try {
          await play(asset, markMapper(ps[i]));
        } catch {
          if (live() && i === 0) return device();
          return finish();
        }
        if (!live()) return;
      }
      finish();
    })();
  }, [stop]);

  const pause = useCallback(() => {
    paused.current = true;
    audio.current?.pause();
    if ("speechSynthesis" in window) speechSynthesis.pause();
    setState((s) => ({ ...s, paused: true }));
  }, []);
  const resume = useCallback(() => {
    paused.current = false;
    audio.current?.play();
    if ("speechSynthesis" in window) speechSynthesis.resume();
    setState((s) => ({ ...s, paused: false }));
  }, []);

  return { state, speak, stop, pause, resume };
}

export type Speech = ReturnType<typeof useSpeech>;

/** Notices under narration: first-play recording (R1-15), the local fallback voice label, or no device voice. */
export function VoiceNotes({ speech, t }: { speech: Speech; t: (k: "voicePreparing" | "voiceRecorded" | "localVoice" | "noVoice") => string }) {
  const s = speech.state;
  if (!s.speaking) return null;
  return (
    <span className="muted small voice-notes">
      {s.preparing && t("voicePreparing")}
      {!s.preparing && s.recorded && t("voiceRecorded")}
      {s.model?.startsWith("piper/") && <span className="ai-tag">{t("localVoice")}</span>}
      {s.voiceMissing && t("noVoice")}
    </span>
  );
}

/** Text with the word currently being spoken highlighted. */
export function Karaoke({ text, charIndex, dir }: { text: string; charIndex: number; dir?: string }) {
  const parts = [...text.matchAll(/\S+|\s+/g)];
  return (
    <span dir={dir ?? "auto"}>
      {parts.map((m, i) => {
        const start = m.index ?? 0;
        const on = charIndex >= start && charIndex < start + m[0].length && m[0].trim() !== "";
        return on ? (
          <mark key={i} className="word-on">
            {m[0]}
          </mark>
        ) : (
          <span key={i}>{m[0]}</span>
        );
      })}
    </span>
  );
}
