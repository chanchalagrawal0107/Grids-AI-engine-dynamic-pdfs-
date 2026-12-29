"""Deterministic PDF layout extraction (PyMuPDF): blocks with kinds, bboxes, language and reading-order text.

Text is rebuilt from glyph positions rather than trusted from the PDF's internal order, because many
producers (Chromium, some DTP tools) write Arabic runs and their diacritics in visual order.
"""
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field

import pymupdf

from ..text import script_lang

_AR = re.compile(r"[؀-ۿﭐ-﷿ﹰ-﻿]")
_LTR = re.compile(r"[A-Za-z0-9À-ɏ½¼¾²³×÷]")
_MARK = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭ]")
_PRESENTATION = re.compile(r"[ﭐ-﷿ﹰ-﻿]")
_LIST = re.compile(r"^\s*(\d{1,3}[.)]|[•▪◦●\-–])\s+")
_CAPTION = re.compile(r"^\s*(figure|fig\.|table|شكل|جدول)\s*\d", re.I)
_EXPECTED = re.compile(r"[\s\w؀-ۿ.,;:!?'\"()\[\]{}\-–—/\\%+=×÷½²³·•…«»،؛؟*&#@$€£<>|_^~`’‘“”]")

Bbox = tuple[float, float, float, float]


@dataclass
class Block:
    kind: str  # heading | paragraph | list_item | box | table | figure | image | caption
    text: str
    bbox: Bbox
    lang: str | None = None
    level: int | None = None  # heading level 1-3
    size: float = 0.0
    bold: bool = False
    meta: dict = field(default_factory=dict)


@dataclass
class PageData:
    page_no: int  # 1-based physical page
    width: float
    height: float
    label: str
    blocks: list[Block]
    lang: str | None
    is_scanned: bool
    quality: float  # share of extracted characters that are expected script/punctuation
    flags: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks if b.text)

    def to_dict(self) -> dict:
        return asdict(self)


# ----------------------------------------------------------------------------- line reconstruction


_MIRRORED = re.compile(r"^([)\]}])(.+)([(\[{])$")


def _cls(text: str) -> str:
    """Strong direction of a word: R (Arabic), L (Latin/digits) or N (punctuation only)."""
    if _AR.search(text):
        return "R"
    return "L" if _LTR.search(text) else "N"


def visual_to_logical(chars: list[tuple[str, float, float, float]], rtl: bool | None = None) -> str:
    """chars: (char, x0, x1, height) of ONE visual line. Returns logical text (simplified bidi on glyph geometry).

    Chromium-style producers draw a letter that carries a diacritic as a zero-width glyph preceded by a
    "space" occupying the letter's real box; such a space is given back to its letter. Remaining spaces
    and visible gaps mark word breaks.
    """
    glyphs, marks, used = [], [], set()
    for i, (c, x0, x1, h) in enumerate(chars):
        if c.isspace():
            continue
        if _MARK.match(c):
            marks.append((c, (x0 + x1) / 2))
            continue
        recovered = x1 - x0 < 0.1
        if recovered:  # zero-width letter: recover its real box
            k = i - 1
            while k >= 0 and _MARK.match(chars[k][0]):
                k -= 1
            if k >= 0 and chars[k][0].isspace() and abs(chars[k][1] - x0) < 0.6:  # a "space" starting at the letter is its placeholder
                x0, x1 = chars[k][1], chars[k][2]
                used.add(k)
            elif k >= 0 and chars[k][1] > x0:  # otherwise it spans up to the previous glyph on its right
                x1 = chars[k][1]
        glyphs.append([(x0 + x1) / 2, c, x0, x1, h, recovered])
    spaces = [(x0 + x1) / 2 for k, (c, x0, x1, h) in enumerate(chars) if c.isspace() and k not in used and x1 - x0 > 0.3]
    arabic = [g for g in glyphs if _AR.match(g[1])]
    for m, xc in marks:  # attach each diacritic to the letter it sits on
        pool = arabic or glyphs
        if pool:
            min(pool, key=lambda g: 0 if g[2] - 0.5 <= xc <= g[3] + 0.5 else abs(g[0] - xc))[1] += m
    if not glyphs:
        return ""

    glyphs.sort(key=lambda g: g[0])
    words, current = [], [glyphs[0]]
    for a, b in zip(glyphs, glyphs[1:]):  # word break: a real space between them, or a gap above ~0.12 line height
        # Gaps next to a recovered (estimated) box are unreliable; only a real space splits there.
        gap_break = not (a[5] or b[5]) and b[2] - a[3] > 0.12 * max(a[4], b[4], 1)
        if gap_break or any(a[0] < s < b[0] for s in spaces):
            words.append(current)
            current = []
        current.append(b)
    words.append(current)
    # Within a word: Arabic glyphs are laid out right-to-left, everything else left-to-right.
    texts = ["".join(g[1] for g in (reversed(w) if _cls("".join(g[1] for g in w)) == "R" else w)) for w in words]

    if rtl is None:  # digits are weak in bidi: only letters vote on the line direction
        rtl = sum(_cls(t) == "R" for t in texts) > sum(bool(re.search("[A-Za-z]", t)) for t in texts)
    if rtl:  # brackets around an LTR run are drawn mirrored (")12(" for "(12)"); punctuation hugging an LTR word ("1." list markers)
        # sits on the RTL side visually: flip both back
        texts = [_MIRRORED.sub(lambda m: "([{"[")]}".index(m.group(1))] + m.group(2) + ")]}"["([{".index(m.group(3))], t) if _cls(t) == "L" else t for t in texts]
        texts = [re.sub(r"^([^\w(\[]+)(.+)$", r"\2\1", t) if _cls(t) == "L" else t for t in texts]
    seq = texts[::-1] if rtl else texts
    opp, own = ("L", "R") if rtl else ("R", "L")
    out, i = [], 0
    while i < len(seq):  # embedded opposite-direction runs (numbers, English in Arabic and vice versa) read in their own order
        if _cls(seq[i]) != opp:
            out.append(seq[i])
            i += 1
            continue
        j = last = i
        while j + 1 < len(seq) and _cls(seq[j + 1]) != own:
            j += 1
            if _cls(seq[j]) == opp:
                last = j
        out.extend(reversed(seq[i:last + 1]))
        i = last + 1
    text = " ".join(out)
    text = _PRESENTATION.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)
    return unicodedata.normalize("NFC", text).strip()


def _visual_lines(chars: list[dict]) -> list[list[dict]]:
    lines: list[list] = []  # [baseline_y, size, chars]
    for ch in chars:
        y, size = ch["origin"][1], ch["bbox"][3] - ch["bbox"][1]
        for ln in lines:
            if abs(ln[0] - y) < 0.45 * max(size, ln[1], 1):
                ln[2].append(ch)
                break
        else:
            lines.append([y, size, [ch]])
    return [ln[2] for ln in sorted(lines, key=lambda ln: ln[0])]


def _chars_text(chars: list[dict], rtl: bool | None) -> str:
    lines = (visual_to_logical([(c["c"], c["bbox"][0], c["bbox"][2], c["bbox"][3] - c["bbox"][1]) for c in ln], rtl) for ln in _visual_lines(chars))
    return "\n".join(t for t in lines if t)


def _block_direction(bbox: Bbox, chars: list[dict], left: float, right: float) -> bool | None:
    """True = RTL. Single-script blocks follow their script. Mixed blocks follow alignment
    (left-aligned = LTR, right-aligned = RTL); full-width mixed blocks fall back to per-line majority."""
    text = "".join(c["c"] for c in chars)
    has_ar, has_en = bool(re.search("[ء-ي]", text)), bool(re.search("[A-Za-z]", text))
    if has_ar != has_en:
        return has_ar
    tol = 6
    at_left, at_right = bbox[0] - left < tol, right - bbox[2] < tol
    if at_left and not at_right:
        return False
    if at_right and not at_left:
        return True
    return None


# ----------------------------------------------------------------------------- geometry helpers


def _inside(inner: Bbox, outer: Bbox, tol: float = 2) -> bool:
    return inner[0] >= outer[0] - tol and inner[1] >= outer[1] - tol and inner[2] <= outer[2] + tol and inner[3] <= outer[3] + tol


def _overlap_ratio(a: Bbox, b: Bbox) -> float:
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    area = (a[2] - a[0]) * (a[3] - a[1])
    return (w * h / area) if w > 0 and h > 0 and area > 0 else 0.0


def _union(boxes: list[Bbox]) -> Bbox:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _merge(values: list[float], tol: float = 2.5) -> list[float]:
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


# ----------------------------------------------------------------------------- tables, boxes, figures


def _segments(drawings: list[dict]) -> tuple[list[tuple], list[tuple]]:
    """Horizontal (y, x0, x1) and vertical (x, y0, y1) rules from stroked lines or thin filled rects."""
    hs, vs = [], []
    for d in drawings:
        for item in d["items"]:
            if item[0] == "l":
                (x0, y0), (x1, y1) = item[1], item[2]
                if abs(y0 - y1) < 1 and abs(x1 - x0) > 4:
                    hs.append((y0, min(x0, x1), max(x0, x1)))
                elif abs(x0 - x1) < 1 and abs(y1 - y0) > 4:
                    vs.append((x0, min(y0, y1), max(y0, y1)))
            elif item[0] == "re":
                r = item[1]
                if r.height <= 2.5 and r.width > 4:
                    hs.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
                elif r.width <= 2.5 and r.height > 4:
                    vs.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
    return hs, vs


def _grids(hs: list[tuple], vs: list[tuple], tol: float = 2.5) -> list[tuple[list[float], list[float]]]:
    """Group touching rules into grids; returns (xs, ys) cell boundaries per grid."""
    segs = [("h", s) for s in hs] + [("v", s) for s in vs]
    parent = list(range(len(segs)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def touches(a, b) -> bool:
        (ka, sa), (kb, sb) = a, b
        if ka == kb:  # collinear and overlapping
            return abs(sa[0] - sb[0]) < tol and sa[1] <= sb[2] + tol and sb[1] <= sa[2] + tol
        h, v = (sa, sb) if ka == "h" else (sb, sa)
        return h[1] - tol <= v[0] <= h[2] + tol and v[1] - tol <= h[0] <= v[2] + tol

    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            if touches(segs[i], segs[j]):
                parent[find(i)] = find(j)
    groups: dict[int, list] = {}
    for i, s in enumerate(segs):
        groups.setdefault(find(i), []).append(s)
    out = []
    for g in groups.values():
        ys = _merge([s[0] for k, s in g if k == "h"])
        xs = _merge([s[0] for k, s in g if k == "v"])
        if len(xs) >= 2 and len(ys) >= 2:
            out.append((xs, ys))
    return out


def _filled_rects(drawings: list[dict]) -> list[Bbox]:
    out = []
    for d in drawings:
        fill = d.get("fill")
        r = d["rect"]
        if fill and min(fill) < 0.97 and r.width > 30 and r.height > 14:
            out.append((r.x0, r.y0, r.x1, r.y1))
    return out


def _figure_regions(drawings: list[dict], exclude: list[Bbox], page_w: float) -> list[Bbox]:
    rects = []
    for d in drawings:
        r = d["rect"]
        b = (r.x0, r.y0, r.x1, r.y1)
        if r.width < 0.5 and r.height < 0.5:
            continue
        if any(_inside(b, e, 3) for e in exclude):
            continue
        if r.height <= 2.5 and r.width > 0.8 * page_w:  # full-width rule, not a diagram
            continue
        rects.append(b)
    gap = 36  # diagram parts closer than half an inch belong together (separate figures are split by captions/text)

    def touch(a: Bbox, c: Bbox) -> bool:  # non-strict, so zero-height lines connect too
        return a[0] - gap <= c[2] and c[0] <= a[2] + gap and a[1] - gap <= c[3] and c[1] <= a[3] + gap

    clusters: list[list[Bbox]] = []
    for b in rects:
        hits = [c for c in clusters if any(touch(b, x) for x in c)]
        merged = [b] + [x for c in hits for x in c]
        clusters = [c for c in clusters if c not in hits] + [merged]
    regions = [_union(c) for c in clusters]
    return [r for r in regions if (r[2] - r[0]) * (r[3] - r[1]) > 2500]


# ----------------------------------------------------------------------------- page + document


@dataclass
class _RawBlock:
    bbox: Bbox
    chars: list[dict]
    size: float
    bold: bool


def _raw_page(page: pymupdf.Page) -> tuple[list[_RawBlock], list[Bbox], list[dict]]:
    d = page.get_text("rawdict")
    texts, images = [], []
    for b in d["blocks"]:
        if b["type"] == 1:
            images.append(tuple(b["bbox"]))
            continue
        chars, sizes, bold = [], [], 0
        for line in b.get("lines", []):
            for span in line["spans"]:
                for ch in span["chars"]:
                    chars.append(ch)
                    if not ch["c"].isspace():
                        sizes.append(round(span["size"] * 2) / 2)
                        bold += bool(span["flags"] & 16) or "bold" in span["font"].lower()
        if sizes:
            texts.append(_RawBlock(tuple(b["bbox"]), chars, statistics.median(sizes), bold > len(sizes) / 2))
    return texts, images, page.get_drawings()


def _page_blocks(page: pymupdf.Page, body: float) -> tuple[list[Block], int, bool]:
    texts, images, drawings = _raw_page(page)
    W, H = page.rect.width, page.rect.height
    left = min((t.bbox[0] for t in texts), default=0)
    right = max((t.bbox[2] for t in texts), default=W)
    all_chars = [c for t in texts for c in t.chars]
    out: list[Block] = []

    # Tables (grids with more than one cell) and boxes (single-cell frames or filled panels).
    hs, vs = _segments(drawings)
    tables, boxes = [], []
    for xs, ys in _grids(hs, vs):
        bbox = (xs[0], ys[0], xs[-1], ys[-1])
        if (len(xs) - 1) * (len(ys) - 1) == 1:
            boxes.append(bbox)
            continue
        cells = [[[] for _ in range(len(xs) - 1)] for _ in range(len(ys) - 1)]
        for ch in all_chars:
            cx, cy = (ch["bbox"][0] + ch["bbox"][2]) / 2, (ch["bbox"][1] + ch["bbox"][3]) / 2
            r = next((i for i in range(len(ys) - 1) if ys[i] <= cy < ys[i + 1]), None)
            c = next((j for j in range(len(xs) - 1) if xs[j] <= cx < xs[j + 1]), None)
            if r is not None and c is not None:
                cells[r][c].append(ch)
        rows = [[_chars_text(cell, None).replace("\n", " ") for cell in row] for row in cells]
        rtl = script_lang(" ".join(" ".join(r) for r in rows)) == "ar"
        if rtl:  # logical column order of an Arabic table runs right-to-left
            rows = [list(reversed(r)) for r in rows]
        tables.append((bbox, rows))
        out.append(Block("table", "\n".join(" | ".join(r) for r in rows), bbox, "ar" if rtl else script_lang(str(rows)), meta={"rows": rows, "rtl": rtl}))
    def prose(r: Bbox) -> bool:  # a callout holds real text; coloured diagram shapes only hold short labels
        return sum(len(c["c"].strip()) for c in all_chars if _inside(tuple(c["bbox"]), r, 1)) >= 30

    boxes = [b for b in boxes if prose(b)]
    boxes += [r for r in _filled_rects(drawings) if not any(_inside(r, t[0]) for t in tables) and prose(r)]
    boxes = [b for b in boxes if not any(b != o and _inside(b, o) for o in boxes)]  # outermost frames only

    figures = _figure_regions(drawings, [t[0] for t in tables] + boxes, W)
    figure_labels: dict[int, list[str]] = {i: [] for i in range(len(figures))}

    for t in texts:
        if any(_overlap_ratio(t.bbox, tb) > 0.6 for tb, _ in tables):
            continue
        text = _chars_text(t.chars, _block_direction(t.bbox, t.chars, left, right))
        if not text:
            continue
        # Short text touching a diagram is one of its labels; the figure grows to include it.
        fig_i = next((i for i, f in enumerate(figures) if _overlap_ratio(t.bbox, (f[0] - 12, f[1] - 12, f[2] + 12, f[3] + 12)) > 0), None)
        if fig_i is not None and t.size < body * 1.25 and len(text) < 60 and not _CAPTION.match(text):
            figure_labels[fig_i].append(text)
            figures[fig_i] = _union([figures[fig_i], t.bbox])
            continue
        lang = script_lang(text)
        ratio = t.size / body if body else 1
        one_line = "\n" not in text
        if ratio >= 1.8:
            kind, level = "heading", 1
        elif ratio >= 1.35:
            kind, level = "heading", 2
        elif ratio >= 1.1 and one_line and len(text) < 90:
            kind, level = "heading", 3
        elif _CAPTION.match(text):
            kind, level = "caption", None
        elif any(_overlap_ratio(t.bbox, b) > 0.8 for b in boxes):
            kind, level = "box", None
        elif _LIST.match(text):
            kind, level = "list_item", None
        else:
            kind, level = "paragraph", None
        out.append(Block(kind, text, t.bbox, lang, level, t.size, t.bold))

    for i, f in enumerate(figures):
        labels = figure_labels[i]
        out.append(Block("figure", " · ".join(labels), f, script_lang(" ".join(labels)), meta={"labels": labels, "source": "vector"}))
    for im in images:
        if (im[2] - im[0]) * (im[3] - im[1]) < 0.85 * W * H:  # page-sized bitmaps are scans, handled by the caller
            out.append(Block("image", "", im, meta={"source": "bitmap"}))

    out.sort(key=lambda b: (round(b.bbox[1] / 4), b.bbox[0]))
    image_area = sum((im[2] - im[0]) * (im[3] - im[1]) for im in images)
    scanned = len("".join(c["c"] for c in all_chars).strip()) < 25 and image_area > 0.5 * W * H
    return out, len(all_chars), scanned


def _body_size(doc: pymupdf.Document) -> float:
    sizes: Counter = Counter()
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                for s in line["spans"]:
                    sizes[round(s["size"] * 2) / 2] += len(s["text"].strip())
    return sizes.most_common(1)[0][0] if sizes else 10.0


def _norm_running(text: str) -> str:
    return re.sub(r"\b([0-9]+|[ivxlcdm]+)\b", "#", text.lower()).strip()


def extract_document(path: str) -> list[PageData]:
    doc = pymupdf.open(path)
    try:
        body = _body_size(doc)
        pages = []
        for page in doc:
            blocks, nchars, scanned = _page_blocks(page, body)
            pages.append((page, blocks, nchars, scanned))

        # Running headers/footers: same normalised text in the top/bottom margin on many pages.
        margin_texts: Counter = Counter()
        for page, blocks, *_ in pages:
            H = page.rect.height
            for b in blocks:
                if b.text and (b.bbox[1] > 0.92 * H or b.bbox[3] < 0.06 * H):
                    margin_texts[_norm_running(b.text)] += 1
        running = {t for t, n in margin_texts.items() if n >= max(3, 0.4 * len(pages))}

        out = []
        for page, blocks, nchars, scanned in pages:
            H = page.rect.height
            kept, footer_label = [], None
            for b in blocks:
                if b.text and (b.bbox[1] > 0.92 * H or b.bbox[3] < 0.06 * H) and _norm_running(b.text) in running:
                    m = re.search(r"([0-9]+|[ivxlcdm]+)\s*$", b.text.lower())
                    footer_label = footer_label or (m.group(1) if m else None)
                    continue
                kept.append(b)
            text = "".join(b.text for b in kept)
            visible = [c for c in text if not c.isspace()]
            quality = round(sum(bool(_EXPECTED.match(c)) for c in visible) / len(visible), 3) if visible else 1.0
            flags = []
            if scanned:
                flags.append("scanned_no_text_layer")
            elif quality < 0.9:
                flags.append("low_text_quality")
            out.append(PageData(page.number + 1, page.rect.width, page.rect.height, page.get_label() or footer_label or str(page.number + 1),
                                kept, script_lang(text), scanned, quality, flags))
        return out
    finally:
        doc.close()
