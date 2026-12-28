import { useCallback, useEffect, useRef, useState } from "react";

// Narration with the device's built-in voices (Web Speech API) until server voices with word timings
// arrive (Phase 6). Word highlighting uses boundary events when the voice reports them, otherwise a
// timed estimate. When the device has no voice for the language, the text is still paced on screen.
export type SpeechState = { text: string; charIndex: number; speaking: boolean; paused: boolean; voiceMissing: boolean };

const IDLE: SpeechState = { text: "", charIndex: -1, speaking: false, paused: false, voiceMissing: false };

function voiceFor(lang: string): SpeechSynthesisVoice | undefined {
  if (!("speechSynthesis" in window)) return undefined;
  return speechSynthesis.getVoices().find((v) => v.lang.toLowerCase().startsWith(lang));
}

export function useSpeech() {
  const [state, setState] = useState<SpeechState>(IDLE);
  const timer = useRef<number | undefined>(undefined);
  const gotBoundary = useRef(false);
  const onEnd = useRef<(() => void) | undefined>(undefined);
  const run = useRef(0);
  const paused = useRef(false);

  const clearTimer = () => window.clearInterval(timer.current);

  const stop = useCallback(() => {
    run.current++;
    clearTimer();
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    setState(IDLE);
  }, []);

  useEffect(() => stop, [stop]);

  const speak = useCallback((text: string, lang: string, opts: { rate?: number; onEnd?: () => void } = {}) => {
    stop();
    const id = ++run.current;
    const rate = opts.rate ?? 1;
    onEnd.current = opts.onEnd;
    const voice = voiceFor(lang);
    gotBoundary.current = false;
    paused.current = false;
    setState({ text, charIndex: 0, speaking: true, paused: false, voiceMissing: !voice });

    const finish = () => {
      if (run.current !== id) return;
      clearTimer();
      setState((s) => ({ ...s, speaking: false, paused: false, charIndex: -1 }));
      onEnd.current?.();
    };
    // Paced highlight: used when the voice sends no word boundaries, or when there is no voice at all.
    const pace = () => {
      const words = [...text.matchAll(/\S+/g)].map((m) => m.index ?? 0);
      let i = 0;
      const ms = (420 * (lang === "ar" ? 1.15 : 1)) / rate;
      timer.current = window.setInterval(() => {
        if (run.current !== id) return clearTimer();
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
      if (e.name !== "word" || run.current !== id) return;
      if (!gotBoundary.current) clearTimer();
      gotBoundary.current = true;
      setState((s) => ({ ...s, charIndex: e.charIndex }));
    };
    u.onend = finish;
    u.onerror = finish;
    speechSynthesis.speak(u);
    window.setTimeout(() => run.current === id && !gotBoundary.current && pace(), 700);
  }, [stop]);

  const pause = useCallback(() => {
    paused.current = true;
    if ("speechSynthesis" in window) speechSynthesis.pause();
    setState((s) => ({ ...s, paused: true }));
  }, []);
  const resume = useCallback(() => {
    paused.current = false;
    if ("speechSynthesis" in window) speechSynthesis.resume();
    setState((s) => ({ ...s, paused: false }));
  }, []);

  return { state, speak, stop, pause, resume };
}

export type Speech = ReturnType<typeof useSpeech>;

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
