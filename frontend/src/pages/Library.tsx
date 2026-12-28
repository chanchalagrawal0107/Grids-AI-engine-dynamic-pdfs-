import { useEffect, useRef, useState } from "react";
import { ApiError, listDocuments, uploadDocument, type DocSummary } from "../api";
import { useI18n, type MsgKey } from "../i18n";

// Recording 1: grade -> semester -> books. A book's "part" maps to the semester it is taught in.
export default function Library() {
  const { t } = useI18n();
  const [docs, setDocs] = useState<DocSummary[] | null>(null);
  const [grade, setGrade] = useState<number | "none" | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let alive = true;
    const load = () => listDocuments().then((d) => alive && setDocs(d), () => alive && setDocs([]));
    load();
    const timer = setInterval(() => docs?.some((d) => d.status === "processing") && load(), 3000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [docs?.some((d) => d.status === "processing")]);

  async function onFile(file: File | undefined) {
    if (!file) return;
    setBusy(true);
    setMessage("");
    try {
      const r = await uploadDocument(file);
      if (r.duplicate) setMessage(t("duplicate"));
      location.hash = r.duplicate ? `#/books/${r.document.id}` : `#/books/${r.document.id}/replay`;
    } catch (e) {
      setMessage(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  if (!docs) return <p>{t("loading")}</p>;

  const grades = [...new Set(docs.map((d) => d.grade ?? ("none" as const)))].sort((a, b) => (a === "none" ? 1 : b === "none" ? -1 : a - b));
  const current = grade ?? grades[0] ?? null;
  const inGrade = docs.filter((d) => (d.grade ?? "none") === current);
  const semesters: { key: string; title: MsgKey; range?: MsgKey; books: DocSummary[]; tone: string }[] = [
    { key: "1", title: "semester1", range: "semester1Range", books: inGrade.filter((d) => d.part === 1), tone: "red" },
    { key: "2", title: "semester2", range: "semester2Range", books: inGrade.filter((d) => d.part === 2), tone: "green" },
  ];
  const others = inGrade.filter((d) => d.part !== 1 && d.part !== 2);
  if (others.length) semesters.push({ key: "x", title: "otherBooks", books: others, tone: "navy" });

  return (
    <section>
      <div className="row between">
        <h1 className="page-title">
          {current === null ? t("library") : current === "none" ? t("unsorted") : t("gradeN", { n: current })}
          {current !== null && <span className="muted"> · {t("chooseSemester")}</span>}
        </h1>
        <label className="btn primary">
          {busy ? t("uploading") : t("upload")}
          <input ref={input} type="file" accept="application/pdf,.pdf" hidden disabled={busy} onChange={(e) => onFile(e.target.files?.[0])} />
        </label>
      </div>
      {message && <p className="card notice">{message}</p>}

      {grades.length > 1 && (
        <nav className="chips" aria-label={t("grade")}>
          {grades.map((g) => (
            <button key={g} className={`chip ${g === current ? "on" : ""}`} onClick={() => setGrade(g)}>
              {g === "none" ? t("unsorted") : t("gradeN", { n: g })}
            </button>
          ))}
        </nav>
      )}

      {docs.length === 0 ? (
        <p className="card notice">{t("empty")}</p>
      ) : (
        <div className="semesters">
          {semesters.map((s, i) => (
            <article key={s.key} className={`semester tone-${s.tone}`}>
              <div className="semester-num">{s.key === "x" ? "…" : i + 1}</div>
              <h2>{t(s.title)}</h2>
              {s.range && <p>{t(s.range)}</p>}
              <div className="covers">
                {s.books.map((d) => (
                  <a key={d.id} className="cover" href={d.status === "processing" ? `#/books/${d.id}/replay` : `#/books/${d.id}`}>
                    <img src={d.cover_url} alt="" loading="lazy" />
                    <span className="cover-title" dir="auto">
                      {d.title ?? d.filename}
                    </span>
                    <span className={`badge st-${d.status}`}>{t(`status_${d.status}` as MsgKey)}</span>
                  </a>
                ))}
              </div>
              <span className="count-pill">{t("booksN", { n: s.books.length })}</span>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
