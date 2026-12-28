"""Word-level extraction accuracy for the Arabic content of the demo book (source text is known)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.documents.extract import extract_document  # noqa: E402

BOOK = Path(__file__).resolve().parents[1] / "demo" / "science-and-life-part-1.pdf"
SOURCE = Path(__file__).resolve().parents[1] / "demo" / "make_demo_book.py"


def arabic_words(text: str) -> list[str]:
    return re.findall(r"[ء-يً-ْٰ]+", text)


def accuracy() -> tuple[float, list[str]]:
    src = set(arabic_words(SOURCE.read_text(encoding="utf-8")))
    got = [w for p in extract_document(str(BOOK)) for b in p.blocks for w in arabic_words(b.text)]
    bad = [w for w in got if w not in src]
    return 1 - len(bad) / len(got), bad


if __name__ == "__main__":
    acc, bad = accuracy()
    print(f"arabic word accuracy {acc:.3%} ({len(bad)} not in source): {bad}")
