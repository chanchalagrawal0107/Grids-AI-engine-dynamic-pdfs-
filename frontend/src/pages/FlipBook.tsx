import { useEffect, useMemo, useState } from "react";
import {
  answerQuestion, getArticle, getArticles, getDocument, getExplainers, getKnowledge, getRound, learnerId,
  type Article, type ArticleRef, type DocDetail, type Explainer as Spec, type Knowledge, type PageInfo, type PracticeQ, type Unit,
} from "../api";
import { Cover } from "../components/BookHome";
import Explainer from "../components/Explainer";
import { useI18n } from "../i18n";

type Leaf =
  | { kind: "cover" } | { kind: "contents" } | { kind: "opener"; unit: Unit } | { kind: "page"; page: PageInfo }
  | { kind: "quiz"; unit: Unit } | { kind: "explainer"; spec: Spec; unit: Unit } | { kind: "map" } | { kind: "end" };

// Recording 3, the book tab: the document's own pages turn as they are, with pages the engine wrote inserted between them.
export default function FlipBook({ docId, startPage }: { docId: string; startPage?: number }) {
  const { t } = useI18n();
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [k, setK] = useState<Knowledge | null>(null);
  const [arts, setArts] = useState<ArticleRef[]>([]);
  const [specs, setSpecs] = useState<Spec[]>([]);
  const [articles, setArticles] = useState<Record<string, Article>>({});
  const [i, setI] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [bigText, setBigText] = useState(false);
  const [index, setIndex] = useState(false);

  useEffect(() => {
    getDocument(docId).then(setDoc);
    getKnowledge(docId).then((x) => {
      setK(x);
      x.units.filter((u) => u.article).forEach((u) => getArticle(docId, u.unit_id).then((a) => setArticles((m) => ({ ...m, [u.unit_id]: a }))));
    });
    getArticles(docId).then(setArts, () => setArts([]));
    getExplainers(docId).then(setSpecs, () => setSpecs([]));
  }, [docId]);

  const leaves = useMemo<Leaf[]>(() => {
    if (!doc) return [];
    const out: Leaf[] = [{ kind: "cover" }, { kind: "contents" }];
    for (const p of doc.pages) {
      const u = doc.outline.find((x) => x.start_page === p.page);
      if (u) out.push({ kind: "opener", unit: u });
      out.push({ kind: "page", page: p });
      const ending = doc.outline.find((x) => x.end_page === p.page);
      if (ending) {
        if (k?.units.find((x) => x.unit_id === ending.id)?.questions) out.push({ kind: "quiz", unit: ending });
        specs.filter((s) => s.unit_id === ending.id).forEach((s) => out.push({ kind: "explainer", spec: s, unit: ending }));
      }
    }
    if (k?.counts.ideas) out.push({ kind: "map" });
    out.push({ kind: "end" });
    return out;
  }, [doc, k, specs]);

  useEffect(() => {  // deep link: #/books/<id>/flip/<page>
    if (startPage && leaves.length) setI(Math.max(0, leaves.findIndex((l) => l.kind === "page" && l.page.page === startPage)));
  }, [leaves.length]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).tagName === "INPUT") return;
      const fwd = document.documentElement.dir === "rtl" ? "ArrowLeft" : "ArrowRight";
      if (e.key === fwd) setI((x) => Math.min(x + 1, leaves.length - 1));
      else if (e.key === (fwd === "ArrowLeft" ? "ArrowRight" : "ArrowLeft")) setI((x) => Math.max(x - 1, 0));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [leaves.length]);

  const shown = leaves[i];
  useEffect(() => {  // "Continue reading" on the book home
    if (shown?.kind === "page") {
      try {
        localStorage.setItem(`lastPage:${docId}`, String(shown.page.page));
      } catch {
        /* storage unavailable */
      }
    }
  }, [i, leaves.length]);

  if (!doc || !leaves.length) return <p>{t("loading")}</p>;
  const leaf = leaves[i];
  const go = (n: number) => setI(Math.min(Math.max(n, 0), leaves.length - 1));
  const toPage = (page: number) => go(leaves.findIndex((l) => l.kind === "page" && l.page.page === page));
  const unitOf = (page: number) => doc.outline.find((u) => u.start_page <= page && page <= u.end_page);
  const here = leaf.kind === "page" ? unitOf(leaf.page.page) : "unit" in leaf ? leaf.unit : undefined;
  const title = doc.title ?? doc.filename;

  return (
    <section className="flipbook">
      <div className="flip-bar">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <b className="grow" dir="auto">{title}{here ? ` · ${here.title}` : ""}</b>
        <span className="muted small">
          {leaf.kind === "page" ? t("pageXofN", { x: leaf.page.label, n: doc.page_count }) : t("addedPage")}
        </span>
        <button className="btn small" onClick={() => setIndex(!index)} aria-pressed={index}>☰ {t("index")}</button>
        <button className="btn small" onClick={() => setZoom(Math.max(0.6, zoom - 0.2))} aria-label={t("zoomOut")}>−</button>
        <button className="btn small" onClick={() => setZoom(Math.min(2, zoom + 0.2))} aria-label={t("zoomIn")}>+</button>
        <button className={`btn small ${bigText ? "primary" : ""}`} onClick={() => setBigText(!bigText)} aria-pressed={bigText}>{t("largeText")}</button>
      </div>

      <div className="flip-body">
        {index && (
          <aside className="card flip-index">
            <h3>{t("contents")}</h3>
            <ol>{doc.outline.map((u) => <li key={u.id}><button className="linklike" onClick={() => go(leaves.findIndex((l) => l.kind === "opener" && l.unit.id === u.id))} dir="auto">{u.title}</button></li>)}</ol>
            {arts.length > 0 && (
              <>
                <h3>{t("articlesIndex")}</h3>
                <ul>{arts.map((a) => <li key={a.label}><button className="linklike" onClick={() => toPage(a.page)} dir="auto"><b>{a.label}</b> {a.title}</button></li>)}</ul>
              </>
            )}
          </aside>
        )}

        <div className="flip-stage">
          <article key={i} className={`flip-leaf leaf-${leaf.kind}`} style={{ "--zoom": zoom } as React.CSSProperties}>
            {leaf.kind === "cover" && (
              <div className="leaf-center">
                <Cover title={title} subtitle={doc.title_alt ?? undefined} />
                <h1 dir="auto">{title}</h1>
                {k?.summary && <p dir="auto">{k.summary.summary}</p>}
              </div>
            )}
            {leaf.kind === "contents" && (
              <div>
                <h2>{t("contents")}</h2>
                <ol className="toc">
                  {doc.outline.map((u) => (
                    <li key={u.id}><button className="linklike" onClick={() => go(leaves.findIndex((l) => l.kind === "opener" && l.unit.id === u.id))} dir="auto">{u.title}</button>
                      <span className="muted small"> · {t("pageN", { n: doc.pages.find((p) => p.page === u.start_page)?.label ?? u.start_page })}</span></li>
                  ))}
                </ol>
              </div>
            )}
            {leaf.kind === "opener" && <Opener unit={leaf.unit} article={articles[leaf.unit.id ?? ""]} docId={docId} />}
            {leaf.kind === "page" && (bigText ? (
              <div className="large-text" dir="auto" style={{ fontSize: `${1.25 * zoom}rem` }}>{leaf.page.text || t("noTextLayer")}</div>
            ) : (
              <img className="flip-page" src={leaf.page.image_url} alt={leaf.page.summary ?? t("pageN", { n: leaf.page.label })} style={{ width: `${100 * zoom}%` }} />
            ))}
            {leaf.kind === "quiz" && <ChapterQuiz docId={docId} unit={leaf.unit} />}
            {leaf.kind === "explainer" && <Explainer spec={leaf.spec} onCite={toPage} />}
            {leaf.kind === "map" && (
              <div className="leaf-center">
                <h2>{t("mindMap")}</h2>
                <p>{t("ideasN", { n: k?.counts.ideas ?? 0 })} · {t("relationsN", { n: k?.counts.relations ?? 0 })}</p>
                <a className="btn primary" href={`#/books/${docId}/map`}>{t("openMap")}</a>
              </div>
            )}
            {leaf.kind === "end" && (
              <div className="leaf-center">
                <h2>{t("bookEnded")}</h2>
                <div className="row">
                  <a className="btn primary" href={`#/books/${docId}/practice`}>{t("practice")}</a>
                  <a className="btn" href={`#/books/${docId}/files`}>{t("files")}</a>
                  <button className="btn ghost-red" onClick={() => go(0)}>{t("fromStart")}</button>
                </div>
              </div>
            )}
          </article>
        </div>

        <nav className="chapter-edge" aria-label={t("contents")}>
          {doc.outline.map((u, n) => (
            <button key={u.id} className={`edge-tab tone-${n % 5} ${here?.id === u.id ? "on" : ""}`} title={u.title}
                    onClick={() => go(leaves.findIndex((l) => l.kind === "opener" && l.unit.id === u.id))}>{n + 1}</button>
          ))}
        </nav>
      </div>

      <div className="flip-controls">
        <button className="arrow" onClick={() => go(i - 1)} disabled={i === 0} aria-label={t("prevPage")}>‹</button>
        <input type="range" min={0} max={leaves.length - 1} value={i} onChange={(e) => go(Number(e.target.value))} aria-label={t("pageSlider")} className="grow" />
        <button className="arrow" onClick={() => go(i + 1)} disabled={i === leaves.length - 1} aria-label={t("nextPage")}>›</button>
      </div>
    </section>
  );
}

function Opener({ unit, article, docId }: { unit: Unit; article?: Article; docId: string }) {
  const { t } = useI18n();
  return (
    <div className="leaf-center opener" dir={article?.lang === "ar" ? "rtl" : "auto"}>
      <p className="muted">{t("chapter")}</p>
      <h2>{unit.title}</h2>
      {article?.intro && <p>{article.intro}</p>}
      {article && (
        <>
          <h3>{t("inThisChapter")}</h3>
          <ul>{article.sections.map((s) => <li key={s.heading}>{s.heading}</li>)}</ul>
          <a className="btn small" href={`#/books/${docId}/explain/${unit.id}`}>📖 {t("readExplanation")}</a>
        </>
      )}
    </div>
  );
}

function ChapterQuiz({ docId, unit }: { docId: string; unit: Unit }) {
  const { t } = useI18n();
  const learner = useMemo(learnerId, []);
  const [qs, setQs] = useState<PracticeQ[]>([]);
  const [picked, setPicked] = useState<Record<string, { choice: number; answer: number; explanation: string }>>({});
  useEffect(() => {
    getRound(docId, learner, unit.id).then((r) => setQs(r.slice(0, 3)));
  }, [unit.id]);
  return (
    <div>
      <p className="muted">{t("chapterQuiz")}</p>
      <h2 dir="auto">{unit.title}</h2>
      {qs.map((q) => {
        const p = picked[q.id];
        return (
          <div key={q.id} className="quiz-leaf" dir="auto">
            <b>{q.question}</b>
            <div className="options">
              {q.options.map((o, n) => (
                <button key={n} className={`tile ${!p ? "" : n === p.answer ? "ok" : n === p.choice ? "bad" : "dim"}`} disabled={Boolean(p)}
                        onClick={() => answerQuestion(docId, learner, q.id, n).then((r) => setPicked((m) => ({ ...m, [q.id]: { choice: n, answer: r.answer, explanation: r.explanation } })))}>{o}</button>
              ))}
            </div>
            {p?.explanation && <p className="small">{p.explanation}</p>}
          </div>
        );
      })}
      <a className="btn small" href={`#/books/${docId}/practice`}>{t("morePractice")}</a>
    </div>
  );
}
