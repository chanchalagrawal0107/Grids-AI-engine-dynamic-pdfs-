import { useEffect, useRef, useState } from "react";
import { askTutor, createTutorSession, learnerId, type Citation, type TutorMessage } from "../api";
import { useI18n } from "../i18n";
import { Karaoke, type Speech } from "../speech";
import Hala from "./Hala";

// "Talk to Teacher Hala" (Recording 1) / "Ask the book" (Recording 3): streamed answers with page citations.
export default function TutorChat({ docId, page, speech, onCite, onClose, initialQuestion }: {
  docId: string; page?: number; speech: Speech; onCite: (c: Citation) => void; onClose: () => void; initialQuestion?: string;
}) {
  const { t } = useI18n();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<TutorMessage[]>([]);
  const [draft, setDraft] = useState(initialQuestion ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    createTutorSession(docId, learnerId()).then((s) => setSessionId(s.id), (e) => setError(String(e.message ?? e)));
  }, [docId]);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });  // braces: newer browsers return a Promise here, which React rejects as a cleanup
  }, [messages]);
  useEffect(() => {
    if (sessionId && initialQuestion) send();  // asked through a shareable link
  }, [sessionId]);

  async function send(e?: React.FormEvent) {
    e?.preventDefault();
    const q = draft.trim();
    if (!q || !sessionId || busy) return;
    setDraft("");
    setError("");
    setBusy(true);
    setMessages((m) => [...m, { role: "user", content: q, citations: [] }, { role: "assistant", content: "", citations: [] }]);
    const patch = (fn: (m: TutorMessage) => TutorMessage) => setMessages((all) => [...all.slice(0, -1), fn(all[all.length - 1])]);
    try {
      await askTutor(sessionId, q, page, (ev) => {
        if (ev.type === "delta") patch((m) => ({ ...m, content: m.content + ev.text }));
        else if (ev.type === "done") patch(() => ev.message);
        else if (ev.type === "error") setError(ev.message);
      });
    } catch (err) {
      setError(String((err as Error).message ?? err));
    } finally {
      setBusy(false);
    }
  }

  const visible = (text: string) => text.replace(/\s*\[\d{1,2}\]/g, "");

  return (
    <aside className="tutor card" role="dialog" aria-label={t("talkToHala")}>
      <div className="tutor-head">
        <Hala mood={busy ? "talking" : "neutral"} size={52} />
        <div className="grow">
          <b>{t("talkToHala")}</b>
          <p className="muted small">{t("tutorHint")}</p>
        </div>
        <button className="round-btn" onClick={() => (speech.stop(), onClose())} aria-label={t("back")}>×</button>
      </div>
      <div className="tutor-log" aria-live="polite">
        {messages.length === 0 && <p className="muted">{t("tutorEmpty")}</p>}
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}`}>
            {m.role === "assistant" ? (
              <>
                <p dir="auto">
                  {speech.state.speaking && speech.state.text === visible(m.content)
                    ? <Karaoke text={visible(m.content)} charIndex={speech.state.charIndex} />
                    : visible(m.content) || "…"}
                </p>
                {m.citations.length > 0 && (
                  <div className="cites">
                    {m.citations.map((c) => (
                      <button key={c.n} className="cite" onClick={() => onCite(c)} title={c.lesson ?? ""}>📖 {c.article ? `${c.article} · ` : ""}{t("pageN", { n: c.label })}</button>
                    ))}
                  </div>
                )}
                {m.meta?.unsupported && <p className="warn small">{t("unsupportedAnswer")}</p>}
                {m.content && !busy && (
                  <button className="speaker-inline" onClick={() => speech.speak(visible(m.content), /[؀-ۿ]/.test(m.content) ? "ar" : "en")} aria-label={t("listenAgain")}>🔊</button>
                )}
              </>
            ) : (
              <p dir="auto">{m.content}</p>
            )}
          </div>
        ))}
        <div ref={end} />
      </div>
      {error && <p className="warn small">{error}</p>}
      <form className="tutor-form" onSubmit={send}>
        <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={t("askPlaceholder")} dir="auto" maxLength={1000} disabled={!sessionId} />
        <button className="btn primary" disabled={busy || !draft.trim() || !sessionId}>{t("send")}</button>
      </form>
    </aside>
  );
}
