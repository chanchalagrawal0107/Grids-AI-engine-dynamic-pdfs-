import { useEffect, useState } from "react";
import { listExports, type ExportFile } from "../api";
import { useI18n } from "../i18n";

const ICON: Record<string, string> = { zip: "🗂", md: "📝", json: "🧩", pdf: "📄", mp4: "🎬", mp3: "🎧" };

// Recording 3, "Files": the offline website, the full text, structured content, the annotated PDF, images, videos and dialogues.
export default function Files({ docId }: { docId: string }) {
  const { t } = useI18n();
  const [files, setFiles] = useState<ExportFile[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    listExports(docId).then(setFiles, (e) => setError(String(e.message ?? e)));
  }, [docId]);
  if (error) return <p className="card notice error">{error}</p>;
  if (!files) return <p>{t("loading")}</p>;
  return (
    <section className="files-page">
      <div className="row">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <h1 className="grow">{t("files")}</h1>
      </div>
      <p className="muted small">{t("filesHint")}</p>
      <ul className="file-list">
        {files.map((f) => (
          <li key={f.url} className="card">
            <span className="file-icon" aria-hidden>{ICON[f.name.split(".").pop() ?? ""] ?? "📦"}</span>
            <span className="grow" dir="auto">{f.label}</span>
            <a className="btn small" href={f.url} download>{t("download")}</a>
          </li>
        ))}
      </ul>
    </section>
  );
}
