"""Extraction against the original demo textbook (demo/science-and-life-part-1.pdf), whose source text is known."""
import re
from collections import Counter
from pathlib import Path

import pytest
from arabic_accuracy import accuracy

from app.documents.extract import extract_document, visual_to_logical

BOOK = str(Path(__file__).resolve().parents[1] / "demo" / "science-and-life-part-1.pdf")


@pytest.fixture(scope="module")
def pages():
    return extract_document(BOOK)


def blocks(pages, page_no, kind=None):
    return [b for b in pages[page_no - 1].blocks if kind is None or b.kind == kind]


def test_page_count_labels_and_language(pages):
    assert len(pages) == 20
    assert [p.label for p in pages[:5]] == ["i", "ii", "iii", "1", "2"]  # front matter in roman numerals
    assert pages[4].lang == "en" and pages[15].lang == "ar"


def test_running_footer_removed(pages):
    assert not any("Science and Life – Part 1 ·" in b.text for p in pages for b in p.blocks)


def test_heading_levels(pages):
    assert [(b.level, b.text) for b in blocks(pages, 4, "heading")][0] == (1, "Unit 1: The Cell and Life")
    assert (2, "Lesson 1.1 Microscopes: A Window on a Tiny World") in [(b.level, b.text) for b in blocks(pages, 5, "heading")]
    assert (3, "Exercises") in [(b.level, b.text) for b in blocks(pages, 5, "heading")]


def test_arabic_heading_with_number_in_logical_order(pages):
    # Chromium writes the runs in visual order: " الكتل الهوائية والجبهات3.1 الدرس"
    assert blocks(pages, 16, "heading")[0].text == "الدرس 3.1 الكتل الهوائية والجبهات"


def test_mixed_direction_heading_follows_alignment(pages):
    assert blocks(pages, 19, "heading")[0].text == "Glossary · مسرد المصطلحات"


def test_arabic_diacritics_and_punctuation_intact(pages):
    box = blocks(pages, 16, "box")[0].text
    assert box == "مصطلح – الكُتلةُ الهوائيّة: حجمٌ كبيرٌ من الهواء متجانسٌ تقريبًا في درجة حرارته ورطوبته."
    assert blocks(pages, 18, "list_item")[0].text.startswith("1. اختر الإجابة الصحيحة")


def test_word_accuracy_against_source(pages):
    acc, bad = accuracy()
    assert acc == 1.0, bad
    src = set(re.findall(r"[A-Za-z]+", Path(BOOK).with_name("make_demo_book.py").read_text(encoding="utf-8")))
    words = [w for p in pages for b in p.blocks for w in re.findall(r"[A-Za-z]+", b.text)]
    assert words and all(w in src for w in words)


def test_tables_have_cells_and_arabic_column_order(pages):
    t = blocks(pages, 5, "table")[0]
    assert t.meta["rows"][0] == ["Eyepiece", "Objective lens", "Total magnification"] and t.meta["rows"][3] == ["10x", "40x", "400x"]
    ar = blocks(pages, 16, "table")[0]
    assert ar.meta["rtl"] and ar.meta["rows"][0] == ["النوع", "مكان التكوّن", "صفاته"]
    assert ar.meta["rows"][1] == ["قطبية قارية", "فوق يابسة باردة", "باردة وجافة"]
    glossary = blocks(pages, 19, "table")[0]
    assert glossary.meta["rows"][1] == ["Magnification", "التكبير", "How many times larger an image appears"]


def test_figures_with_labels_captions_and_images(pages):
    fig = blocks(pages, 5, "figure")
    assert len(fig) == 1 and fig[0].meta["labels"] == ["Eyepiece (10x)", "Objective lens", "Focus knob", "Stage", "Light source"]
    assert len(blocks(pages, 8, "figure")) == 1  # one diagram, not one per shape
    assert blocks(pages, 12, "figure") and blocks(pages, 16, "figure")[0].lang == "ar"
    assert blocks(pages, 6, "image")  # the bitmap illustration
    assert blocks(pages, 16, "caption")[0].text == "شكل 3.1 جبهة هوائية بين هواء بارد وهواء دافئ."


def test_definition_boxes_and_lists(pages):
    kinds = Counter(b.kind for p in pages for b in p.blocks)
    assert kinds["box"] == 7 and kinds["table"] == 7 and kinds["figure"] == 6
    assert blocks(pages, 5, "box")[0].text.startswith("Key term – Magnification:")
    assert blocks(pages, 5, "list_item")[1].text.startswith("2. A student uses")


def test_scanned_page_detected_and_flagged(pages):
    last = pages[-1]
    assert last.is_scanned and last.flags == ["scanned_no_text_layer"] and not last.text
    assert all(not p.is_scanned for p in pages[:-1])


def test_visual_to_logical_unit():
    # Visual-order glyphs (x0, x1) for "الدرس 3" laid out right-to-left: "3" left of "الدرس"
    glyphs = [("3", 10, 15, 12), (" ", 15, 18, 12), ("س", 18, 22, 12), ("ر", 22, 26, 12), ("د", 26, 30, 12), ("ل", 30, 33, 12), ("ا", 33, 36, 12)]
    assert visual_to_logical(glyphs) == "الدرس 3"
    assert visual_to_logical([("H", 0, 5, 10), ("i", 5, 7, 10)]) == "Hi"
