"""Cut a page's extracted blocks into learning sections and choose each section's activity kind.

Deterministic and explainable: every section records the rule (`reason`) that chose its kind, which the
UI shows as the rationale ("a labelled diagram is easier to understand when explained").
"""
import re
from dataclasses import dataclass, field

from ..text import search_norm

# Open questions invite discussion (dialogue); definite ones can be checked (quiz).
_OPEN = re.compile(
    r"^(why|how\b|explain|describe|discuss|think|what do you think|in your own words|define .* in your own words|"
    r"لماذا|كيف|اشرح|صف|فكّ?ر|ناقش|ما رأيك|بأسلوبك)", re.I)
_QUESTION_HEADING = re.compile(r"(exercise|question|review|think|check|choose|correct answer|true or false|تمارين|أسئلة|اختر|فكّ?ر|صح أم خطأ)", re.I)
_ACTIVITY_HEADING = re.compile(r"(activity|steps|instructions|experiment|نشاط|خطوات|تجربة)", re.I)
_CHOICES = re.compile(r"\(\s*([a-dأ-د])\s*\)\s*([^()]+?)(?=\s*\(\s*[a-dأ-د]\s*\)|$)")
_NUMBER = re.compile(r"^\s*\d{1,3}[.)]\s*")
_KEY_TERM = re.compile(r"^(?:key term|مصطلح)\s*[–\-:]\s*(.+?)\s*:", re.I)
MAX_TEXT = 900
MAX_PAIRS = 6


@dataclass
class Draft:
    page_no: int
    kind: str
    reason: str
    heading: str
    title: str
    blocks: list[dict] = field(default_factory=list)
    source: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n".join(b["text"] for b in self.blocks if b["text"])

    @property
    def bbox(self) -> list[float]:
        bs = [b["bbox"] for b in self.blocks]
        return [round(min(b[0] for b in bs), 2), round(min(b[1] for b in bs), 2), round(max(b[2] for b in bs), 2), round(max(b[3] for b in bs), 2)]


def strip_number(text: str) -> str:
    return _NUMBER.sub("", text).strip()


def parse_choices(item: str) -> tuple[str, list[str]]:
    """'Q: (a) x (b) y (c) z' -> ('Q:', ['x', 'y', 'z']); no choices -> (item, [])."""
    matches = _CHOICES.findall(item)
    if len(matches) < 2:
        return item, []
    stem = item[: item.find("(")].strip()
    return stem, [m[1].strip() for m in matches]


def is_open(question: str) -> bool:
    return bool(_OPEN.match(strip_number(question)))


def table_pairs(rows: list[list[str]]) -> tuple[list[str], list[list[str]]] | None:
    """Pick two columns that form distinct one-to-one pairs (for a matching game), or None.

    Left: first column whose values are all distinct. Right: first later distinct non-numeric column,
    else the last distinct column (formula tables: object <-> result)."""
    if len(rows) < 4 or len(rows[0]) < 2:
        return None
    header, body = rows[0], [r for r in rows[1:] if all(c.strip() for c in r)]
    cols = list(zip(*body)) if body else []

    def distinct(i: int) -> bool:
        return len({search_norm(v) for v in cols[i]}) == len(cols[i])

    def numeric(i: int) -> bool:
        return all(re.fullmatch(r"[\d.,\s×x%]+[a-zA-Z/²]*", v.strip()) for v in cols[i])

    left = next((i for i in range(len(cols)) if distinct(i)), None)
    if left is None:
        return None
    later = [i for i in range(left + 1, len(cols)) if distinct(i)]
    right = next((i for i in later if not numeric(i)), later[-1] if later else None)
    if right is None:
        return None
    return [header[left], header[right]], [[r[left], r[right]] for r in body][:MAX_PAIRS]


def _title_from(text: str, fallback: str) -> str:
    m = _KEY_TERM.match(text)
    if m:
        return m.group(1).strip()
    return fallback or text.split("\n")[0][:60]


def cut_page(page_no: int, blocks: list[dict], context: dict) -> list[Draft]:
    """blocks: dicts with id, kind, level, text, bbox, meta (reading order). context carries the current
    lesson title and sub-heading across pages (exercise lists often start on the previous page)."""
    drafts: list[Draft] = []
    group: list[dict] = []
    group_kind: str | None = None  # "text" | "list"

    def flush():
        nonlocal group, group_kind
        if not group:
            return
        heading = context.get("h3") or context.get("lesson", "")
        if group_kind == "list":
            items = [strip_number(b["text"]) for b in group]
            questions = (context.get("h3") and _QUESTION_HEADING.search(context["h3"])) or any(t.rstrip().endswith(("?", "؟")) or parse_choices(t)[1] for t in items)
            if questions:
                parsed = [parse_choices(i) for i in items]
                open_n = sum(is_open(i) for i in items)
                kind = "dialogue" if open_n > len(items) - open_n else "quiz"
                reason = "open_questions" if kind == "dialogue" else ("choice_questions" if any(c for _, c in parsed) else "definite_questions")
                source = {"items": [{"text": stem if choices else i, "choices": choices} for (stem, choices), i in zip(parsed, items)]}
                drafts.append(Draft(page_no, kind, reason, heading, heading or items[0][:60], group, source))
            else:
                reason = "steps_to_follow" if context.get("h3") and _ACTIVITY_HEADING.search(context["h3"]) else "read_aloud"
                drafts.append(Draft(page_no, "listen", reason, heading, heading or items[0][:60], group, {"items": items}))
        else:
            text = "\n".join(b["text"] for b in group)
            q = text.rstrip().endswith(("?", "؟")) or (context.get("h3") and _QUESTION_HEADING.search(context["h3"]))
            if q:
                drafts.append(Draft(page_no, "dialogue", "open_questions", heading, heading or text[:60], group, {"items": [{"text": text, "choices": []}]}))
            else:
                drafts.append(Draft(page_no, "listen", "read_aloud", heading, _title_from(text, heading), group, {}))
        group, group_kind = [], None

    i = 0
    while i < len(blocks):
        b = blocks[i]
        k = b["kind"]
        if k == "heading":
            flush()
            if (b["level"] or 3) <= 2:
                context.update(lesson=b["text"], h3="")
            else:
                context["h3"] = b["text"]
        elif k in ("figure", "image"):
            flush()
            members = [b]
            if i + 1 < len(blocks) and blocks[i + 1]["kind"] == "caption":
                members.append(blocks[i + 1])
                i += 1
            caption = next((m["text"] for m in members if m["kind"] == "caption"), "")
            labels = b.get("meta", {}).get("labels", [])
            title = re.sub(r"^\s*(figure|fig\.|شكل)\s*[\d.]+\s*", "", caption, flags=re.I).strip() or context.get("h3") or context.get("lesson", "")
            drafts.append(Draft(page_no, "video", "picture_needs_explaining", context.get("h3") or context.get("lesson", ""), title, members,
                                {"caption": caption, "labels": labels}))
        elif k == "table":
            flush()
            rows = b.get("meta", {}).get("rows", [])
            pairs = table_pairs(rows)
            heading = context.get("h3") or context.get("lesson", "")
            if pairs:
                drafts.append(Draft(page_no, "game", "pairs_to_match", heading, heading or " ↔ ".join(pairs[0]), [b], {"columns": pairs[0], "pairs": pairs[1], "rows": rows}))
            else:
                drafts.append(Draft(page_no, "quiz", "table_to_check", heading, heading or rows[0][0], [b], {"rows": rows, "items": []}))
        elif k == "box":
            flush()
            drafts.append(Draft(page_no, "listen", "key_term", context.get("h3") or context.get("lesson", ""), _title_from(b["text"], ""), [b], {}))
        elif k == "caption":
            if drafts and drafts[-1].kind == "video":
                drafts[-1].blocks.append(b)
        elif k == "list_item":
            if group_kind != "list":
                flush()
                group_kind = "list"
            group.append(b)
        else:  # paragraph
            if group_kind != "text" or sum(len(x["text"]) for x in group) + len(b["text"]) > MAX_TEXT:
                flush()
                group_kind = "text"
            group.append(b)
        i += 1
    flush()
    return drafts
