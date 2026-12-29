import { useState } from "react";
import type { Explainer as Spec, Tree } from "../api";
import { useI18n } from "../i18n";

/** Interprets the server-validated expression tree (no eval): numbers, inputs, arithmetic, comparisons, and/or, min/max. */
export function evaluate(t: Tree, v: Record<string, number>): number | boolean {
  if ("num" in t) return t.num;
  if ("var" in t) return v[t.var] ?? 0;
  const a = t.args.map((x) => evaluate(x, v)) as number[];
  switch (t.op) {
    case "+": return a[0] + a[1];
    case "-": return a[0] - a[1];
    case "*": return a[0] * a[1];
    case "/": return a[1] ? a[0] / a[1] : NaN;
    case "neg": return -a[0];
    case "<": return a[0] < a[1];
    case "<=": return a[0] <= a[1];
    case ">": return a[0] > a[1];
    case ">=": return a[0] >= a[1];
    case "==": return a[0] === a[1];
    case "!=": return a[0] !== a[1];
    case "and": return a.every(Boolean);
    case "or": return a.some(Boolean);
    case "min": return Math.min(...a);
    case "max": return Math.max(...a);
  }
  return NaN;
}

// Recording 3 (R3-06): an interactive explainer grounded in a cited article: calculator, rule check, comparison or decision flow.
export default function Explainer({ spec, onCite }: { spec: Spec; onCite?: (page: number) => void }) {
  const { t } = useI18n();
  const [vals, setVals] = useState<Record<string, number>>(() => Object.fromEntries((spec.inputs ?? []).map((i) => [i.name, i.default])));
  const [node, setNode] = useState(spec.start ?? "");
  const c = spec.citation;
  const inputs = (spec.inputs ?? []).map((i) => (
    <label key={i.name} className="ex-input">
      <span>{i.label}</span>
      <input type="range" min={i.min} max={i.max} step={(i.max - i.min) > 50 ? 1 : 0.5} value={vals[i.name]} onChange={(e) => setVals({ ...vals, [i.name]: Number(e.target.value) })} />
      <input type="number" min={i.min} max={i.max} value={vals[i.name]} onChange={(e) => setVals({ ...vals, [i.name]: Number(e.target.value) })} />
      <span className="muted small">{i.unit}</span>
    </label>
  ));
  let body;
  if (spec.kind === "calculator" && spec.tree) {
    const r = Number(evaluate(spec.tree, vals));
    body = (
      <>
        {inputs}
        <p className="ex-result">{spec.result_label}: <b>{Number.isFinite(r) ? Math.round(r * 100) / 100 : "—"}</b> {spec.result_unit}</p>
        <p className="muted small" dir="ltr">{spec.formula}</p>
      </>
    );
  } else if (spec.kind === "rule_check") {
    const hits = (spec.rules ?? []).filter((r) => evaluate(r.tree, vals));
    body = (
      <>
        {inputs}
        <ul className="ex-rules">
          {hits.length ? hits.map((r, k) => <li key={k} className="warn">⚠ {r.message}</li>) : <li className="ok">✔ {spec.ok_message || t("noRuleBroken")}</li>}
        </ul>
      </>
    );
  } else if (spec.kind === "comparison") {
    body = (
      <table className="ex-table">
        <thead><tr>{spec.columns?.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{spec.rows?.map((r, k) => <tr key={k}>{r.map((x, j) => <td key={j}>{x}</td>)}</tr>)}</tbody>
      </table>
    );
  } else {
    const n = spec.nodes?.find((x) => x.id === node);
    body = n && (
      <div className="ex-flow">
        <p className={n.outcome ? "ex-result" : ""}>{n.outcome || n.question}</p>
        {n.outcome ? (
          <button className="btn small" onClick={() => setNode(spec.start ?? "")}>↺ {t("fromStart")}</button>
        ) : (
          <div className="row">
            <button className="btn small" onClick={() => setNode(n.yes)}>✔ {t("yes")}</button>
            <button className="btn small" onClick={() => setNode(n.no)}>✖ {t("no")}</button>
          </div>
        )}
      </div>
    );
  }
  return (
    <div className={`card explainer ex-${spec.kind}`} dir={spec.lang === "ar" ? "rtl" : "ltr"}>
      <p className="muted small">{t(`ex_${spec.kind}` as "ex_calculator")}</p>
      <h3>{spec.title}</h3>
      {body}
      <button className="cite" onClick={() => onCite?.(c.page)}>📖 {c.article ? `${c.article}${c.article_title ? ` – ${c.article_title}` : ""} · ` : ""}{t("pageN", { n: c.page_label })}</button>
      <p className="muted small">{spec.review === "approved" ? t("teacherApproved") : t("aiMedia")}</p>
    </div>
  );
}
