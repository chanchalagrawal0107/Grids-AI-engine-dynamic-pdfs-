"""Arabic/English text helpers shared by extraction, prompts and search."""
import re
import unicodedata

ARABIC_LETTER = re.compile(r"[ء-يٮ-ۓۺ-ۿ]")
LATIN_LETTER = re.compile(r"[A-Za-z]")
TASHKEEL = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭ]")
_PRESENTATION = re.compile(r"[ﭐ-﷿ﹰ-﻿]")
# Some PDF producers emit each mark *before* its base letter, separated by a space ("ال ُك َت ُل").
_MARK_BEFORE_LETTER = re.compile(r"\s*([ً-ٰٟ]+)([ء-ي])")
_MARK_AFTER_SPACE = re.compile(r"(?:^|\s)[ً-ٰٟ]")
_LEADING_PUNCT = re.compile(r'^([.،؛:!؟"»«]+)(.*)$', re.S)


def script_lang(text: str) -> str | None:
    """'ar', 'en' or None when the text has no letters."""
    ar, en = len(ARABIC_LETTER.findall(text)), len(LATIN_LETTER.findall(text))
    if not ar and not en:
        return None
    return "ar" if ar > en else "en"


def strip_tashkeel(text: str) -> str:
    return TASHKEEL.sub("", text)


def repair_pdf_arabic(line: str) -> str:
    """Undo common PDF-extraction damage to Arabic, without touching correct text.

    - presentation-form glyphs -> base letters (NFKC on those code points only, so ½ or ² stay intact)
    - marks emitted before their base letter -> moved after it, only when the line shows that pattern
    - RTL sentence-final punctuation that bidi moved to the line start -> moved back to the end
    """
    if not ARABIC_LETTER.search(line) and not _PRESENTATION.search(line):
        return line
    line = _PRESENTATION.sub(lambda m: unicodedata.normalize("NFKC", m.group()), line)
    marks = len(re.findall(r"[ً-ٰٟ]", line))
    if marks and len(_MARK_AFTER_SPACE.findall(line)) * 2 >= marks:
        line = _MARK_BEFORE_LETTER.sub(r"\2\1", line)
    # ponytail: punctuation heuristic for Arabic-dominant lines only; bidi-aware reordering if PDFs need it.
    if script_lang(line) == "ar":
        m = _LEADING_PUNCT.match(line)
        if m and m.group(2).strip():
            line = m.group(2).rstrip() + m.group(1)[::-1]
    return line


_ARTICLE_EN = re.compile(r"^\s*(?:Article|Art\.)\s+(\d+)\b\s*[-–—:.)]*\s*(.*)$", re.I | re.S)
_ARTICLE_AR = re.compile(r"^\s*(?:ال)?مادة\s*\(?\s*([0-9٠-٩]+)\s*\)?\s*[-–—:.]*\s*(.*)$", re.S)


def article_heading(text: str) -> tuple[int, str, str] | None:
    """(number, label, title) when text opens a legal article: "Article 5 – Overtime", "المادة (13) مكافأة ..." (Recording 3)."""
    m = _ARTICLE_EN.match(text)
    if m:
        return int(m.group(1)), f"Article {m.group(1)}", m.group(2).strip()
    m = _ARTICLE_AR.match(strip_tashkeel(text))
    if m:
        n = int(m.group(1).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")))
        return n, f"المادة {n}", m.group(2).strip()
    return None


# The tags that fence book text in prompts. Text from a document can't close the fence early (prompt injection, PDF-14).
_FENCE = re.compile(r"<\s*/?\s*(?:book|sources|page|system|instructions?)\b[^>]*>", re.I)


def for_llm(text: str) -> str:
    """Model input form: fence tags removed, diacritics removed (qwen3 misreads diacritised Arabic, README §M.3), whitespace collapsed."""
    return re.sub(r"[ \t]+", " ", strip_tashkeel(_FENCE.sub(" ", text))).strip()


def search_norm(text: str) -> str:
    """Normalisation applied identically to indexed text and queries."""
    t = strip_tashkeel(text).replace("ـ", "")  # tatweel
    t = re.sub("[إأآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
    return t.lower()
