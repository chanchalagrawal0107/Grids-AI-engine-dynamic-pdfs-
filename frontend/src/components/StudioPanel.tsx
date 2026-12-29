import { useEffect, useState } from "react";
import { createMedia, listMedia, type DocDetail, type MediaKind, type MediaSummary } from "../api";
import { useI18n, type MsgKey } from "../i18n";

const ICON: Record<MediaKind, string> = { lesson_video: "🎬", book_video: "🎬", dialogue: "🎧" };

export const mediaHref = (m: MediaSummary) => `#/books/${m.document_id}/media/${m.id}${m.status === "ready" ? "" : "/replay"}`;

// Recording 2 (lesson video) and Recording 3 (book video, two-voice dialogues): what the studio can make for this book.
export default function StudioPanel({ doc }: { doc: DocDetail }) {
  const { t } = useI18n();
  const [media, setMedia] = useState<MediaSummary[]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    listMedia(doc.id).then(setMedia, () => setMedia([]));
  }, [doc.id]);

  function make(kind: MediaKind, scope?: string) {
    setBusy(kind + scope);
    createMedia(doc.id, kind, scope)
      .then((m) => (location.hash = mediaHref(m)), (e) => setError(String(e.message ?? e)))
      .finally(() => setBusy(""));
  }

  function Item({ kind, scope, label }: { kind: MediaKind; scope?: string; label: string }) {
    const made = media.filter((m) => m.kind === kind && m.scope_id === (scope ?? null));
    return (
      <span className="studio-item">
        {made.map((m) => (
          <a key={m.id} className={`badge mst-${m.status}`} href={mediaHref(m)}>
            {ICON[kind]} {m.lang.toUpperCase()} · {t(`mstatus_${m.status}` as MsgKey)}
          </a>
        ))}
        {(!made.length || made.every((m) => m.status === "failed")) && (
          <button className="btn small" disabled={busy === kind + scope} onClick={() => make(kind, scope)}>
            {ICON[kind]} {label}
          </button>
        )}
      </span>
    );
  }

  return (
    <div className="card studio" id="studio">
      <h2>{t("studio")}</h2>
      <p className="muted small">{t("studioHint")}</p>
      {error && <p className="notice error">{error}</p>}
      <div className="row">
        <Item kind="book_video" label={t("bookVideo")} />
        <Item kind="dialogue" label={t("bookDialogue")} />
      </div>
      <ul className="studio-units">
        {doc.outline.map((u) => (
          <li key={u.id}>
            <div className="row">
              <b dir="auto" className="grow">{u.title}</b>
              <Item kind="dialogue" scope={u.id} label={t("unitDialogue")} />
            </div>
            <ul>
              {u.lessons.map((l) => (
                <li key={l.id} className="row">
                  <span dir="auto" className="grow">{l.title}</span>
                  <Item kind="lesson_video" scope={l.id} label={t("lessonVideo")} />
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </div>
  );
}
