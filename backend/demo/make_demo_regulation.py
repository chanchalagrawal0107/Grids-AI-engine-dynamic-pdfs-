"""Builds the original demo regulation for Matn mode (Recording 3): demo/model-workplace-regulation.pdf

A FICTIONAL regulation written for this project (Recording 3 used a real labour law, which is not reproduced). It has
chapters and numbered articles ("Article 4", "المادة (13)"), with concrete numbers that explainers can calculate with.
Chapters 1-3 are in English, chapter 4 in Arabic.

Usage:  python demo/make_demo_regulation.py   (from backend/, needs Chrome or Edge like make_demo_book.py)
"""
import tempfile
from pathlib import Path

import pymupdf

from make_demo_book import CSS, find_browser, print_pdf

OUT = Path(__file__).resolve().parent / "model-workplace-regulation.pdf"
TITLE = "Model Workplace Regulation (fictional)"


def art(n: int, title: str, *paras: str, ar: bool = False) -> str:
    head = f"المادة ({n}) {title}" if ar else f"Article {n} – {title}"
    return f"<h3>{head}</h3>" + "".join(f"<p>{p}</p>" for p in paras)


HTML = f"""<!doctype html><html><head><meta charset="utf-8"><title>{TITLE}</title><style>{CSS}
h3 {{ color: #234e70; }}</style></head><body>
<div class="cover"><div class="t" style="font-size:30pt">Model Workplace Regulation</div><div class="ta" style="font-size:28pt">اللائحة النموذجية للعمل</div>
<div class="g">A fictional regulation for demonstrating the Grids AI Engine</div>
<div class="note">This document is invented. It is not the law of any country and must not be used as legal advice.</div></div>

<section class="page"><h2>Contents</h2>
<p><b>Chapter One: General Provisions</b> – Articles 1 to 3</p>
<p><b>Chapter Two: Working Hours and Rest</b> – Articles 4 to 7</p>
<p><b>Chapter Three: Leave</b> – Articles 8 to 11</p>
<p dir="rtl"><b>الفصل الرابع: إنهاء العمل والأجور</b> – المواد 12 إلى 15</p></section>

<section class="page"><h2>Chapter One: General Provisions</h2>
{art(1, "Purpose", "This regulation sets the minimum rights and duties of workers and employers in every workplace it covers. A contract may give the worker better conditions, but never worse ones.")}
{art(2, "Definitions", "Worker: a person who works for an employer in return for a wage. Employer: a person or organisation that employs one or more workers. Wage: everything paid to the worker for the work, in money or in kind. Normal hourly wage: the monthly wage divided by 195.")}
{art(3, "Scope", "This regulation applies to every worker aged 16 or over. It does not apply to members of the employer's family who work without a wage.")}
</section>

<section class="page"><h2>Chapter Two: Working Hours and Rest</h2>
{art(4, "Working hours", "Normal working hours may not exceed 8 hours in one day or 45 hours in one week.")}
{art(5, "Overtime", "Work beyond the normal working hours is overtime. It must be agreed by the worker and is paid at 150% of the normal hourly wage. Overtime may not exceed 12 hours in one week.")}
{art(6, "Daily rest break", "A worker who works more than 5 consecutive hours is entitled to a rest break of at least 1 hour. The rest break is not counted as working time.")}
{art(7, "Weekly rest", "Every worker is entitled to a weekly rest of at least 24 consecutive hours, normally on Friday. A worker who works on the weekly rest day is paid at 150% of the normal hourly wage and receives another day of rest.")}
</section>

<section class="page"><h2>Chapter Three: Leave</h2>
{art(8, "Annual leave", "A worker is entitled to 14 working days of paid annual leave each year. After 5 years of service with the same employer, the annual leave becomes 21 working days.")}
{art(9, "Sick leave", "A worker who is ill, with a medical certificate, is entitled to 14 days of sick leave on full wage each year, followed by 14 more days on half wage.")}
{art(10, "Maternity leave", "A worker who gives birth is entitled to 10 weeks of maternity leave on full wage. Her employer may not end her contract during this leave.")}
{art(11, "Compassionate leave", "A worker is entitled to 3 days of paid leave on the death of a close relative.")}
</section>

<section class="page" dir="rtl" lang="ar"><h2>الفصل الرابع: إنهاء العمل والأجور</h2>
{art(12, "مهلة الإشعار", "على من يريد إنهاء عقد العمل غير محدد المدة من الطرفين أن يُشعر الطرف الآخر كتابيًا قبل 30 يومًا على الأقل.", ar=True)}
{art(13, "مكافأة نهاية الخدمة", "يستحق العامل عند انتهاء خدمته مكافأة تساوي أجر شهر واحد عن كل سنة قضاها في العمل، وتُحسب عن كسور السنة بنسبتها.", ar=True)}
{art(14, "الاقتطاع من الأجر", "لا يجوز لصاحب العمل أن يقتطع من أجر العامل أكثر من 10% من الأجر الشهري، إلا بقرار من المحكمة.", ar=True)}
{art(15, "العقوبات", "يُعاقب صاحب العمل الذي يخالف أحكام هذه اللائحة بغرامة قدرها 100 دينار عن كل عامل وقعت بحقه المخالفة، وتُضاعف الغرامة عند تكرار المخالفة.", ar=True)}
</section>
</body></html>"""


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "raw.pdf"
        print_pdf(HTML, raw, find_browser())
        doc = pymupdf.open(raw)
        for i, page in enumerate(doc):
            if i:
                page.insert_text((page.rect.width / 2 - 80, page.rect.height - 28), f"Model Workplace Regulation  ·  {i}", fontsize=8.5, fontname="helv", color=(0.35, 0.35, 0.35))
        doc.set_metadata({"title": TITLE, "subject": "Fictional workplace regulation (demo document)", "author": "Grids AI Engine demo content",
                          "keywords": "regulation, articles, working hours, leave, bilingual", "creator": "make_demo_regulation.py"})
        doc.save(OUT, garbage=3, deflate=True)
        doc.close()
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB, {len(pymupdf.open(OUT))} pages)")


if __name__ == "__main__":
    main()
