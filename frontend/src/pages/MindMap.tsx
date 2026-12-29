import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { getMindMap, type MindMap as Map } from "../api";
import { useI18n } from "../i18n";

type Key = string; // `${unitId}:${ideaIndex}`
type Edge = { a: Key; b: Key; label: string; cross: boolean };

// Recording 3: one column per chapter, ideas as nodes, relations as lines; choosing an idea highlights its connections.
export default function MindMap({ docId }: { docId: string }) {
  const { t } = useI18n();
  const [map, setMap] = useState<Map | null>(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<Key | null>(null);
  const [boxes, setBoxes] = useState<Record<Key, DOMRect>>({});
  const wrap = useRef<HTMLDivElement>(null);
  const nodes = useRef<Record<Key, HTMLButtonElement | null>>({});

  useEffect(() => {
    getMindMap(docId).then(setMap, (e) => setError(String(e.message ?? e)));
  }, [docId]);

  // Lines are drawn between the measured cards; re-measure when the layout changes.
  useLayoutEffect(() => {
    const measure = () => {
      const origin = wrap.current?.getBoundingClientRect();
      if (!origin) return;
      const next: Record<Key, DOMRect> = {};
      for (const [k, el] of Object.entries(nodes.current)) {
        if (!el) continue;
        const r = el.getBoundingClientRect();
        next[k] = new DOMRect(r.x - origin.x + wrap.current!.scrollLeft, r.y - origin.y, r.width, r.height);
      }
      setBoxes(next);
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [map]);

  if (error) return <p className="card notice error">{error}</p>;
  if (!map) return <p>{t("loading")}</p>;
  const units = map.units.filter((u) => u.review !== "rejected");
  const edges: Edge[] = [
    ...units.flatMap((u) => u.relations.map((r) => ({ a: `${u.unit_id}:${r.source}`, b: `${u.unit_id}:${r.target}`, label: r.label, cross: false }))),
    ...map.links.map((l) => ({ a: `${l.source[0]}:${l.source[1]}`, b: `${l.target[0]}:${l.target[1]}`, label: l.shared.join(", "), cross: true })),
  ];
  const near = new Set(picked ? edges.filter((e) => e.a === picked || e.b === picked).flatMap((e) => [e.a, e.b]) : []);
  const idea = (k: Key) => {
    const [u, i] = k.split(":");
    return units.find((x) => x.unit_id === u)?.ideas[Number(i)];
  };
  const centre = (r: DOMRect) => [r.x + r.width / 2, r.y + r.height / 2];
  const sel = picked ? idea(picked) : null;

  return (
    <section className="mindmap-page">
      <div className="row">
        <a className="btn ghost-red" href={`#/books/${docId}`}>{t("back")}</a>
        <h1 className="grow">{t("mindMap")}</h1>
        <span className="muted small">{t("ideasN", { n: units.reduce((n, u) => n + u.ideas.length, 0) })} · {t("relationsN", { n: edges.length })}</span>
      </div>
      <p className="muted small">{t("mapHint")}</p>
      <div className="mindmap" ref={wrap} dir="ltr">
        <svg className="map-lines" aria-hidden>
          {edges.map((e, i) => {
            const a = boxes[e.a], b = boxes[e.b];
            if (!a || !b) return null;
            const [, y1] = centre(a), [, y2] = centre(b);
            const on = picked && (e.a === picked || e.b === picked);
            const [l, r, ly, ry] = a.x <= b.x ? [a, b, y1, y2] : [b, a, y2, y1];
            // same column: leave and re-enter on the card's outer edge, bowing out sideways; across columns: edge to edge
            const d = Math.abs(a.x - b.x) < 5
              ? `M${a.right},${y1} C${a.right + 18 + Math.abs(y2 - y1) / 4},${y1} ${b.right + 18 + Math.abs(y2 - y1) / 4},${y2} ${b.right},${y2}`
              : `M${l.right},${ly} C${l.right + 30},${ly} ${r.x - 30},${ry} ${r.x},${ry}`;
            return <path key={i} d={d} className={`${e.cross ? "cross" : ""} ${on ? "on" : picked ? "dim" : ""}`} />;
          })}
        </svg>
        {units.map((u) => (
          <div key={u.unit_id} className="map-col">
            <h2 dir="auto">{u.title}</h2>
            {u.ideas.map((x, i) => {
              const k = `${u.unit_id}:${i}`;
              return (
                <button key={k} ref={(el) => { nodes.current[k] = el; }} className={`idea ${picked === k ? "picked" : near.has(k) ? "near" : picked ? "dim" : ""}`}
                        onClick={() => setPicked(picked === k ? null : k)} aria-pressed={picked === k} dir="auto">
                  {x.label}
                </button>
              );
            })}
          </div>
        ))}
      </div>
      {sel && picked && (
        <div className="card idea-detail">
          <h3 dir="auto">{sel.label}</h3>
          {sel.detail && <p dir="auto">{sel.detail}</p>}
          <ul>
            {edges.filter((e) => e.a === picked || e.b === picked).map((e, i) => (
              <li key={i} dir="auto">
                {e.cross ? `↔ ${idea(e.a === picked ? e.b : e.a)?.label} (${t("sharedTerm")}: ${e.label})` : e.a === picked ? `${e.label} → ${idea(e.b)?.label}` : `${idea(e.a)?.label} → ${e.label}`}
              </li>
            ))}
          </ul>
          {sel.pages.map((p) => <a key={p} className="cite" href={`#/books/${docId}/read/${p}`}>📖 {t("openInBook")}</a>)}
        </div>
      )}
    </section>
  );
}
