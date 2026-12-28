import type { DialogueQ, Kind, QuizQ, SectionContent } from "../api";
import { useI18n, type MsgKey } from "../i18n";
import { KIND_ICON } from "./Activities";
import Hala from "./Hala";

// A still preview of an activity (replay step 5: "the section became ...").
export default function Preview({ kind, title, content, cropUrl }: { kind: Kind; title: string; content: SectionContent | null; cropUrl: string }) {
  const { t } = useI18n();
  const c = content ?? {};
  return (
    <div className="preview card">
      <span className={`kind-badge k-${kind}`}>{KIND_ICON[kind]} {t(`kind_${kind}` as MsgKey)}</span>
      <h3 dir="auto">{title}</h3>
      {kind === "video" && c.slides?.[0] && (
        <div className="pv-video">
          <img src={cropUrl} alt="" />
          <p dir="auto"><Hala mood="talking" size={34} /> {c.slides[0].narration}</p>
        </div>
      )}
      {kind === "game" && (
        <div className="pv-pairs">
          {c.pairs?.slice(0, 4).map((p, i) => (
            <div key={i} className="pv-pair"><span dir="auto">{p.left}</span><i /><span dir="auto">{p.right}</span></div>
          ))}
        </div>
      )}
      {kind === "quiz" && c.questions?.[0] && (
        <div className="pv-quiz">
          <p dir="auto">{c.questions[0].question}</p>
          {(c.questions[0] as QuizQ).options?.map((o, i) => (
            <span key={i} className={`pv-opt ${i === (c.questions![0] as QuizQ).answer ? "ok" : ""}`} dir="auto">{o}</span>
          ))}
        </div>
      )}
      {kind === "dialogue" && c.questions?.[0] && <p className="pv-q" dir="auto">💬 {(c.questions[0] as DialogueQ).question}</p>}
      {kind === "listen" && <p className="pv-text" dir="auto">{(c.text ?? "").slice(0, 220)}{(c.text ?? "").length > 220 ? "…" : ""}</p>}
    </div>
  );
}
