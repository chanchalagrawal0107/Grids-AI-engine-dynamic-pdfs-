import type { PageInfo, Unit } from "../api";
import { useI18n } from "../i18n";

const TONES = ["red", "blue", "green", "gold", "purple"];

// Recording 1, step 3: each colour is a unit, each box a lesson with its page thumbnails.
export default function LessonBoard({ units, pages }: { units: Unit[]; pages: PageInfo[] }) {
  const { t } = useI18n();
  const thumb = (n: number) => pages.find((p) => p.page === n)?.thumb_url;
  return (
    <div className="board">
      {units.map((u, ui) =>
        u.lessons.map((l, li) => (
          <article key={`${ui}-${li}`} className={`lesson-box tone-${TONES[ui % TONES.length]}`} style={{ animationDelay: `${(ui * 3 + li) * 60}ms` }}>
            <h3 dir="auto">{l.title}</h3>
            <p className="muted small" dir="auto">
              {u.title} · {t("pageN", { n: pages.find((p) => p.page === l.start_page)?.label ?? l.start_page })}
            </p>
            <div className="mini-thumbs">
              {Array.from({ length: Math.min(4, l.end_page - l.start_page + 1) }, (_, i) => l.start_page + i).map((n) =>
                thumb(n) ? <img key={n} src={thumb(n)} alt="" loading="lazy" /> : null,
              )}
            </div>
          </article>
        )),
      )}
    </div>
  );
}
