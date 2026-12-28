import pytest

from app.text import for_llm, repair_pdf_arabic, script_lang, search_norm, strip_tashkeel


@pytest.mark.parametrize("text,lang", [("الكتل الهوائية", "ar"), ("Air masses", "en"), ("123 + 4", None), ("Air mass كتلة هوائية", "ar")])
def test_script_lang(text, lang):
    assert script_lang(text) == lang


def test_repairs_marks_emitted_before_letters():
    # Real Edge/Chromium extraction output for "الكُتَلُ الهوائيةُ أجسامٌ"
    assert repair_pdf_arabic("ال ُك َت ُل الهوائي ُة أجسا ٌم") == "الكُتَلُ الهوائيةُ أجسامٌ"


def test_correct_diacritised_text_is_untouched():
    for s in ("الكُتَلُ الهوائيةُ أجسامٌ كبيرةٌ", "كَتَبَ الطالبُ الدرسَ"):
        assert repair_pdf_arabic(s) == s


def test_presentation_forms_normalised_but_math_symbols_kept():
    assert repair_pdf_arabic("ﺍﻟﻄﻘﺲ") == "الطقس"
    assert repair_pdf_arabic("KE = ½ m v²") == "KE = ½ m v²"


def test_leading_punctuation_moved_back_for_arabic_lines():
    assert repair_pdf_arabic('."الكلمة "سلام') == 'الكلمة "سلام".'
    assert repair_pdf_arabic(". English line") == ". English line"


def test_llm_and_search_normalisation():
    assert strip_tashkeel("المِجْهَرُ") == "المجهر"
    assert for_llm("ما   وظيفة المِجْهَرِ؟") == "ما وظيفة المجهر؟"
    assert search_norm("الكُتلةُ الهوائيّة") == search_norm("الكتله الهوائيه") == "الكتله الهوائيه"
    assert search_norm("إبرة أداة") == "ابره اداه"
    assert search_norm("Microscope") == "microscope"
