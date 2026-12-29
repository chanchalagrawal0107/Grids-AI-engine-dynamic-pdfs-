import { useEffect, useMemo, useState } from "react";
import { answerQuestion, getPractice, getRound, learnerId, type AnswerResult, type PracticeQ, type UnitMastery } from "../api";
import Hala from "../components/Hala";
import { useI18n } from "../i18n";

// Recording 3, "Practice" (تدرّب): the question bank, a chapter filter, rounds of 10 and mastery per chapter.
export default function Practice({ docId }: { docId: string }) {
  const { t } = useI18n();
  const learner = useMemo(learnerId, []);
  const [units, setUnits] = useState<UnitMastery[]>([]);
  const [total, setTotal] = useState(0);
  const [unit, setUnit] = useState<string | undefined>();
  const [round, setRound] = useState<PracticeQ[] | null>(null);
  const [i, setI] = useState(0);
  const [result, setResult] = useState<(AnswerResult & { choice: number }) | null>(null);
  const [score, setScore] = useState(0);
  const [error, setError] = useState("");

  const load = () => getPractice(docId, learner).then((p) => (setUnits(p.units), setTotal(p.total)), (e) => setError(String(e.message ?? e)));
  useEffect(() => {
    load();
  }, [docId]);

  const start = () => getRound(docId, learner, unit).then((qs) => (setRound(qs), setI(0), setScore(0), setResult(null)));
  const q = round?.[i];
  const choose = (choice: number) => {
    if (!q || result) return;
    answerQuestion(docId, learner, q.id, choice).then((r) => {
      setResult({ ...r, choice });
      if (r.correct) setScore((s) => s + 1);
    });
  };
  const next = () => (setResult(null), setI(i + 1));
  const shown = unit ? units.filter((u) => u.unit_id === unit) : units;
  const pool = shown.reduce((n, u) => n + u.total, 0);

  if (error) return <p className="card notice error">{error}</p>;
  return (
    <section className="practice">
      <div className="row">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <h1 className="grow">{t("practice")}</h1>
        <span className="muted small">{t("questionsN", { n: total })}</span>
      </div>

      {!round ? (
        <div className="card">
          <p className="chips" role="group" aria-label={t("chapter")}>
            <button className={`chip ${!unit ? "on" : ""}`} onClick={() => setUnit(undefined)}>{t("allChapters")}</button>
            {units.map((u) => <button key={u.unit_id} className={`chip ${unit === u.unit_id ? "on" : ""}`} onClick={() => setUnit(u.unit_id)} dir="auto">{u.title}</button>)}
          </p>
          <ul className="mastery-list">
            {shown.map((u) => (
              <li key={u.unit_id}>
                <span dir="auto" className="grow">{u.title}</span>
                <span className="mastery-bar" role="meter" aria-valuenow={u.mastery} aria-valuemin={0} aria-valuemax={100} aria-label={t("mastery")}>
                  <span style={{ width: `${u.mastery}%` }} />
                </span>
                <b>{u.mastery}%</b>
                <span className="muted small">{t("masteredOf", { a: u.mastered, b: u.total })}</span>
              </li>
            ))}
          </ul>
          <button className="btn primary" disabled={!pool} onClick={start}>{t("startRound", { n: Math.min(10, pool) })}</button>
        </div>
      ) : q ? (
        <div className="card practice-q" dir="auto">
          <p className="muted small">{t("nOfM", { n: i + 1, m: round.length })} · {q.origin === "book" ? t("fromTheBookQ") : t("aiSuggested")}</p>
          <h2 dir="auto">{q.question}</h2>
          <div className="options">
            {q.options.map((o, k) => {
              const cls = !result ? "" : k === result.answer ? "ok" : k === result.choice ? "bad" : "dim";
              return <button key={k} className={`tile ${cls}`} onClick={() => choose(k)} disabled={Boolean(result)} dir="auto">{o}</button>;
            })}
          </div>
          {result && (
            <div className="feedback">
              <Hala mood={result.correct ? "happy" : "thinking"} size={56} />
              <div>
                <b>{result.correct ? t("praise") : t("notQuite")}</b>
                {result.explanation && <p dir="auto">{result.explanation}</p>}
                {result.pages.map((p) => <a key={p} className="cite" href={`#/books/${docId}/read/${p}`}>📖 {t("openInBook")}</a>)}
              </div>
              <button className="btn primary" onClick={next}>{t("next")}</button>
            </div>
          )}
        </div>
      ) : (
        <div className="card quiz-end">
          <Hala mood="happy" size={80} />
          <h2>{t("roundDone", { x: score, n: round.length })}</h2>
          <div className="row">
            <button className="btn primary" onClick={() => (load(), start())}>{t("anotherRound")}</button>
            <button className="btn" onClick={() => (load(), setRound(null))}>{t("seeMastery")}</button>
          </div>
        </div>
      )}
    </section>
  );
}
