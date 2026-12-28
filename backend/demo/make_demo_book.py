"""Builds the original bilingual demo textbook: demo/science-and-life-part-1.pdf

All content is original (written for this project); it is not copied from any curriculum book.
HTML -> PDF through headless Chrome/Edge (real-world text shaping and ToUnicode maps, like most
published PDFs), then PyMuPDF adds footers, page labels, metadata and one simulated scanned page.

Usage:  python demo/make_demo_book.py          (from backend/, with the venv active)
Needs:  Chrome or Edge (set CHROME_PATH if not found), pymupdf.
"""
import base64
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
OUT = HERE / "science-and-life-part-1.pdf"
TITLE = "Science and Life – Part 1"
FRONT_PAGES = 3  # cover, contents, introduction -> labelled i, ii, iii

CSS = """
@page { size: A4; margin: 18mm 17mm 22mm 17mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #1d1d1f; }
h1 { font-size: 24pt; color: #8c2a2a; margin: 0 0 8pt; }
h2 { font-size: 16pt; color: #234e70; margin: 0 0 6pt; }
h3 { font-size: 12pt; color: #1d1d1f; margin: 12pt 0 4pt; }
p { margin: 0 0 6pt; text-align: justify; }
.page { break-before: page; }
.box { background: #fdf1d6; border: 1.2pt solid #c99a2e; padding: 6pt 9pt; margin: 8pt 0; }
.box b { color: #8a5a00; }
table { border-collapse: collapse; margin: 6pt 0 8pt; }
th, td { border: 1px solid #444; padding: 3pt 7pt; vertical-align: top; }
th { background: #e8eef4; }
figure { margin: 8pt 0; text-align: center; }
figcaption { font-size: 9pt; font-style: italic; color: #444; }
ol li, ul li { margin-bottom: 2pt; }
.cover { text-align: center; padding-top: 70pt; }
.cover .t { font-size: 40pt; font-weight: 700; color: #8c2a2a; }
.cover .ta { font-size: 34pt; font-weight: 700; color: #8c2a2a; direction: rtl; }
.cover .g { font-size: 16pt; margin-top: 18pt; }
.cover .note { font-size: 9pt; color: #666; margin-top: 220pt; }
.toc td { border: none; padding: 1pt 6pt; }
.toc .u td { font-weight: 700; padding-top: 6pt; }
[dir=rtl] p { text-align: justify; }
.sheet { border: 2pt dashed #555; padding: 12pt; }
"""

# ----------------------------------------------------------------------------- diagrams (SVG, vector in the PDF)

MICROSCOPE = """<svg width="330" height="250" viewBox="0 0 330 250" font-size="11" font-family="Arial">
<rect x="70" y="225" width="120" height="14" fill="#556" />
<rect x="118" y="60" width="16" height="150" fill="#889" />
<rect x="95" y="20" width="22" height="70" fill="#aab" transform="rotate(-15 106 55)"/>
<rect x="60" y="150" width="110" height="8" fill="#334" />
<rect x="85" y="100" width="14" height="40" fill="#99a" />
<circle cx="92" cy="200" r="11" fill="#dde" stroke="#334"/>
<circle cx="140" cy="120" r="9" fill="#bbc" stroke="#334"/>
<g stroke="#000"><line x1="112" y1="25" x2="210" y2="25"/><line x1="99" y1="130" x2="210" y2="95"/>
<line x1="170" y1="154" x2="210" y2="150"/><line x1="149" y1="120" x2="210" y2="122"/><line x1="103" y1="200" x2="210" y2="200"/></g>
<text x="214" y="29">Eyepiece (10x)</text><text x="214" y="99">Objective lens</text><text x="214" y="126">Focus knob</text>
<text x="214" y="154">Stage</text><text x="214" y="204">Light source</text></svg>"""

CELLS = """<svg width="420" height="190" viewBox="0 0 420 190" font-size="11" font-family="Arial">
<rect x="20" y="20" width="160" height="130" rx="6" fill="#d9f0d0" stroke="#2f6b2f" stroke-width="5"/>
<rect x="30" y="30" width="140" height="110" rx="4" fill="#eef8e8" stroke="#6a9" />
<circle cx="120" cy="80" r="20" fill="#c9b2e0" stroke="#5a3d80"/>
<ellipse cx="60" cy="60" rx="12" ry="7" fill="#4c9a4c"/><ellipse cx="70" cy="115" rx="12" ry="7" fill="#4c9a4c"/>
<ellipse cx="270" cy="85" rx="85" ry="62" fill="#fde5dc" stroke="#a05040" stroke-width="2"/>
<circle cx="285" cy="80" r="20" fill="#c9b2e0" stroke="#5a3d80"/>
<text x="55" y="170">Plant cell</text><text x="240" y="170">Animal cell</text>
<text x="104" y="84">nucleus</text><text x="268" y="84">nucleus</text>
<text x="190" y="20">cell wall</text><line x1="188" y1="17" x2="178" y2="28" stroke="#000"/>
<text x="340" y="30">cell membrane</text><line x1="338" y1="34" x2="330" y2="48" stroke="#000"/>
<text x="2" y="12">chloroplast</text></svg>"""

MITOSIS = """<svg width="440" height="120" viewBox="0 0 440 120" font-size="10.5" font-family="Arial">
<g fill="#fde5dc" stroke="#a05040" stroke-width="2"><circle cx="55" cy="50" r="38"/><circle cx="165" cy="50" r="38"/>
<ellipse cx="285" cy="50" rx="52" ry="34"/><circle cx="380" cy="50" r="26"/><circle cx="420" cy="50" r="18" opacity=".8"/></g>
<circle cx="55" cy="50" r="15" fill="#c9b2e0"/>
<g stroke="#5a3d80" stroke-width="4"><line x1="150" y1="40" x2="160" y2="60"/><line x1="170" y1="38" x2="178" y2="62"/>
<line x1="258" y1="40" x2="258" y2="62"/><line x1="312" y1="40" x2="312" y2="62"/></g>
<text x="20" y="108">1. Copying</text><text x="128" y="108">2. Lining up</text><text x="245" y="108">3. Separating</text><text x="360" y="108">4. Two cells</text></svg>"""

SHELF = """<svg width="380" height="170" viewBox="0 0 380 170" font-size="11" font-family="Arial">
<line x1="20" y1="150" x2="360" y2="150" stroke="#333" stroke-width="2"/>
<rect x="60" y="110" width="70" height="6" fill="#875"/><rect x="170" y="70" width="70" height="6" fill="#875"/><rect x="280" y="30" width="70" height="6" fill="#875"/>
<circle cx="95" cy="100" r="10" fill="#d33"/><circle cx="205" cy="60" r="10" fill="#d33"/><circle cx="315" cy="20" r="10" fill="#d33"/>
<text x="70" y="135">h = 0.5 m</text><text x="180" y="95">h = 1.0 m</text><text x="290" y="55">h = 1.5 m</text></svg>"""

PENDULUM = """<svg width="340" height="180" viewBox="0 0 340 180" font-size="11" font-family="Arial">
<line x1="60" y1="15" x2="280" y2="15" stroke="#333" stroke-width="3"/>
<g stroke="#666" stroke-dasharray="4 3"><line x1="170" y1="15" x2="80" y2="110"/><line x1="170" y1="15" x2="260" y2="110"/></g>
<line x1="170" y1="15" x2="170" y2="140" stroke="#333"/>
<circle cx="80" cy="110" r="11" fill="#58c"/><circle cx="260" cy="110" r="11" fill="#58c"/><circle cx="170" cy="140" r="11" fill="#d33"/>
<text x="10" y="135">A: highest (most PE)</text><text x="125" y="170">B: lowest (most KE)</text><text x="235" y="135">C: highest again</text></svg>"""

FRONTS = """<svg width="400" height="170" viewBox="0 0 400 170" font-size="13" font-family="Segoe UI, Arial" direction="rtl">
<path d="M20 130 Q 200 20 380 130 Z" fill="#cfe3f7" stroke="#2f5a88"/>
<path d="M20 130 L 200 60 L 380 130 Z" fill="#f9d3cd" opacity=".75"/>
<line x1="10" y1="130" x2="390" y2="130" stroke="#333" stroke-width="2"/>
<text x="300" y="155">هواء بارد</text><text x="120" y="155">هواء دافئ</text><text x="250" y="45">جبهة هوائية</text>
<line x1="230" y1="50" x2="200" y2="62" stroke="#000"/></svg>"""


def svg_png_data_uri(svg: str, zoom: float = 2.0) -> str:
    """Rasterise an SVG with MuPDF so the book also contains a real bitmap image."""
    doc = pymupdf.open(stream=svg.encode(), filetype="svg")
    png = doc[0].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
    return "data:image/png;base64," + base64.b64encode(png).decode()


ONION_CELLS = """<svg width="300" height="150" viewBox="0 0 300 150"><rect width="300" height="150" fill="#f4efe2"/>
""" + "".join(
    f'<rect x="{8 + c * 48 + (r % 2) * 20}" y="{8 + r * 34}" width="44" height="30" rx="3" fill="#efe3c0" stroke="#8a6d2a" stroke-width="2"/>'
    f'<circle cx="{22 + c * 48 + (r % 2) * 20}" cy="{20 + r * 34}" r="5" fill="#7a5a9a"/>'
    for r in range(4) for c in range(6) if 8 + c * 48 + (r % 2) * 20 < 260
) + "</svg>"

# ----------------------------------------------------------------------------- content


def fig(svg: str, caption: str) -> str:
    return f"<figure>{svg}<figcaption>{caption}</figcaption></figure>"


def table(head: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{h}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{body}</table>"


def ol(items: list[str]) -> str:
    return "<ol>" + "".join(f"<li>{i}</li>" for i in items) + "</ol>"


def unit_opener(title: str, intro: str, lessons: list[str], rtl: bool = False) -> str:
    label = "في هذه الوحدة" if rtl else "In this unit"
    return f'<section class="page"{" dir=rtl lang=ar" if rtl else ""}><h1>{title}</h1><p>{intro}</p><h3>{label}</h3>{ol(lessons)}</section>'


def build_html(toc_pages: dict[str, str]) -> str:
    def p(title: str) -> str:
        return toc_pages.get(title, "…")

    toc_rows = []
    for unit, lessons in OUTLINE:
        toc_rows.append(f'<tr class="u"><td>{unit}</td><td>{p(unit)}</td></tr>')
        toc_rows += [f"<tr><td>&nbsp;&nbsp;&nbsp;{l}</td><td>{p(l)}</td></tr>" for l in lessons]
    toc_rows.append(f'<tr class="u"><td>Glossary · مسرد المصطلحات</td><td>{p("Glossary · مسرد المصطلحات")}</td></tr>')
    toc_rows.append(f'<tr class="u"><td>Activity Sheet: Observing Onion Cells</td><td>{p("Activity Sheet: Observing Onion Cells")}</td></tr>')

    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{TITLE}</title><style>{CSS}</style></head><body>
<div class="cover"><div class="t">Science and Life</div><div class="ta">العلوم والحياة</div>
<div class="g">Grade 8 · Part 1</div><div class="g" dir="rtl">الصف الثامن · الجزء الأول</div>
<div class="note">Original demonstration textbook written for the Grids AI Engine. It is not a real curriculum book.</div></div>

<section class="page"><h2>Contents</h2><table class="toc">{''.join(toc_rows)}</table></section>

<section class="page"><h2>To the Student</h2>
<p>Science is a way of asking questions about the world and testing the answers carefully. In this book you will look through
microscopes at living cells, measure the energy of moving and falling objects, and learn how scientists observe the weather.</p>
<p>Each lesson starts with the main ideas, explains them with diagrams and tables, and ends with exercises. Key terms are shown in
coloured boxes. Units 1 and 2 are written in English; Unit 3 is written in Arabic, and the glossary at the end gives every key term
in both languages.</p>
<div dir="rtl" lang="ar"><h3>إلى الطالب</h3>
<p>العلم طريقةٌ لطرح الأسئلة عن العالم من حولنا واختبار إجاباتها بعناية. ستتعلّم في هذا الكتاب كيف ننظر إلى الخلايا الحيّة،
وكيف نقيس الطاقة، وكيف يرصد العلماء الطقس. في نهاية كل درس تمارين تساعدك على مراجعة ما تعلّمت.</p></div></section>

{unit_opener("Unit 1: The Cell and Life", "All living things, from the smallest bacteria to the tallest trees, are made of cells. In this unit you will learn how microscopes revealed cells, what is inside a cell, and how one cell becomes two.", OUTLINE[0][1])}

<section class="page"><h2>Lesson 1.1 Microscopes: A Window on a Tiny World</h2>
<p>Our eyes cannot see objects smaller than about one tenth of a millimetre. For most of history, people had no idea that pond
water was full of tiny living things. That changed when craftspeople learned to grind glass into curved lenses. A curved lens bends
light so that an object looks larger than it really is.</p>
<p>Early microscopes used a single small lens. Later, scientists placed two lenses one above the other. This design is called a
compound microscope, and it is the type you will use in the school laboratory.</p>
<div class="box"><b>Key term – Magnification:</b> how many times larger an object appears through a lens than it does to the eye alone.
Total magnification = eyepiece magnification × objective magnification.</div>
{fig(MICROSCOPE, "Figure 1.1 The main parts of a compound microscope.")}
<h3>Parts and their jobs</h3>
<p>The eyepiece is the lens you look through. The objective lens is close to the specimen and gives most of the magnification.
The specimen is placed on a glass slide that rests on the stage. A light source shines through the slide, and the focus knob moves
the lenses until the image is sharp.</p>
<h3>Working out magnification</h3>
{table(["Eyepiece", "Objective lens", "Total magnification"], [["10x", "4x", "40x"], ["10x", "10x", "100x"], ["10x", "40x", "400x"]])}
<p>A cell that looks 2 mm wide through a 400x microscope is really only 2 ÷ 400 = 0.005 mm wide.</p>
<h3>Exercises</h3>
{ol(["Which lens of a compound microscope is closest to the specimen?",
     "A student uses a 10x eyepiece and a 40x objective. What is the total magnification?",
     "Why must light pass through the slide before it reaches the objective lens?",
     "An object looks 6 mm long at 100x. How long is it really?"])}
</section>

<section class="page"><h2>Lesson 1.2 Inside the Cell</h2>
<p>A cell is the smallest unit that can carry out all the processes of life. It takes in food, releases energy, gets rid of waste
and can make copies of itself. Cells come in many shapes, but most of them share the same basic parts.</p>
<div class="box"><b>Key term – Cell:</b> the basic structural and functional unit of every living thing.</div>
{fig(CELLS, "Figure 1.2 A plant cell (left) and an animal cell (right).")}
<p>The cell membrane is a thin, flexible layer that controls what enters and leaves the cell. Inside it is the cytoplasm, a jelly-like
fluid where many chemical reactions happen. The nucleus contains the cell's genetic information and controls its activities.</p>
<p>Plant cells have two extra structures. A stiff cell wall made of cellulose surrounds the membrane and keeps the cell's shape.
Chloroplasts contain a green substance called chlorophyll that captures light energy for photosynthesis.</p>
<h3>Comparing plant and animal cells</h3>
{table(["Structure", "Plant cell", "Animal cell"], [["Cell membrane", "Yes", "Yes"], ["Nucleus", "Yes", "Yes"], ["Cytoplasm", "Yes", "Yes"], ["Cell wall", "Yes", "No"], ["Chloroplasts", "Yes", "No"]])}
<figure><img src="{svg_png_data_uri(ONION_CELLS)}" width="300" height="150"/><figcaption>Figure 1.3 Onion skin cells seen at 100x (illustration).</figcaption></figure>
<h3>Exercises</h3>
{ol(["Name two structures found in plant cells but not in animal cells.",
     "What is the job of the cell membrane?",
     "Why are onion skin cells not green even though they are plant cells?"])}
</section>

<section class="page"><h2>Lesson 1.3 How Cells Divide</h2>
<p>You grew from a single cell. Your body now contains many millions of cells because cells divide. When a cell divides, it first
copies its genetic information so that each new cell receives a complete set.</p>
{fig(MITOSIS, "Figure 1.4 The main stages of cell division (simplified).")}
<p>First the genetic material is copied. The copies then line up in the middle of the cell and are pulled apart to opposite ends.
Finally the cell pinches in the middle, forming two new cells that are identical to the original. This type of division is called mitosis.</p>
<div class="box"><b>Key term – Mitosis:</b> cell division that produces two identical cells, used for growth and repair.</div>
<h3>Exercises</h3>
{ol(["Put the stages of mitosis in order: separating, copying, two cells, lining up.",
     "Give one reason why the body needs to make new cells."])}
</section>

<section class="page"><h2>Unit 1 Review Questions</h2>
<h3>Choose the correct answer</h3>
{ol(["The part of a microscope that holds the slide is the: (a) eyepiece (b) stage (c) objective lens",
     "Which structure controls the activities of the cell? (a) nucleus (b) cell wall (c) cytoplasm",
     "Mitosis produces: (a) one cell (b) two identical cells (c) four different cells"])}
<h3>True or false</h3>
{ol(["Animal cells have chloroplasts.", "Total magnification is the eyepiece magnification plus the objective magnification.", "Every living thing is made of cells."])}
<h3>Think deeper</h3>
<p>Why do you think the discovery of the microscope changed medicine? Write three sentences.</p>
</section>

{unit_opener("Unit 2: Energy in Motion", "Energy makes things happen. A rolling ball, a falling apple and a swinging pendulum all have energy. In this unit you will measure energy and see how it changes from one form to another.", OUTLINE[1][1])}

<section class="page"><h2>Lesson 2.1 Kinetic Energy</h2>
<p>Any object that is moving has kinetic energy. The faster it moves and the more mass it has, the more kinetic energy it carries.
A truck moving slowly can have more kinetic energy than a bicycle moving fast, because the truck has much more mass.</p>
<div class="box"><b>Key term – Kinetic energy (KE):</b> the energy an object has because it is moving. KE = ½ × mass × speed²,
measured in joules (J) when mass is in kilograms and speed in metres per second.</div>
<h3>Worked examples</h3>
{table(["Object", "Mass (kg)", "Speed (m/s)", "Kinetic energy (J)"], [["Football", "0.4", "10", "20"], ["Cyclist and bicycle", "80", "5", "1000"], ["Small car", "1000", "20", "200000"]])}
<p>Notice that doubling the speed multiplies the kinetic energy by four, because speed is squared in the formula.</p>
<h3>Exercises</h3>
{ol(["Calculate the kinetic energy of a 2 kg ball moving at 3 m/s.", "If a runner doubles her speed, what happens to her kinetic energy?"])}
</section>

<section class="page"><h2>Lesson 2.2 Potential Energy</h2>
<p>An object that has been lifted above the ground has gravitational potential energy. It is stored energy: when the object falls,
the stored energy changes into kinetic energy.</p>
<div class="box"><b>Key term – Gravitational potential energy (PE):</b> energy stored because of an object's height. PE = mass × g × height,
where g is about 10 N/kg on Earth.</div>
{fig(SHELF, "Figure 2.1 The same 1 kg ball placed on shelves at three heights.")}
{table(["Height (m)", "Potential energy of a 1 kg ball (J)"], [["0.5", "5"], ["1.0", "10"], ["1.5", "15"]])}
<h3>Exercises</h3>
{ol(["How much potential energy does a 3 kg box have on a shelf 2 m high?", "Which shelf in Figure 2.1 gives the ball the most potential energy? Explain."])}
</section>

<section class="page"><h2>Lesson 2.3 Conservation of Energy</h2>
<p>Energy cannot be created or destroyed. It can only change from one form to another. This is called the law of conservation of energy.</p>
{fig(PENDULUM, "Figure 2.2 A swinging pendulum changes potential energy into kinetic energy and back.")}
<p>At point A the pendulum is highest and stops for a moment, so it has the most potential energy and no kinetic energy. As it swings
down to B its potential energy becomes kinetic energy, and it moves fastest. Climbing up to C, the kinetic energy turns back into
potential energy. In real life a little energy is changed into heat by air resistance, so the swing slowly gets smaller.</p>
<h3>Exercises</h3>
{ol(["Where is the pendulum moving fastest?", "Why does a real pendulum eventually stop swinging?"])}
</section>

<section class="page"><h2>Unit 2 Review Questions</h2>
{ol(["Define kinetic energy in your own words.", "A 50 kg student climbs 3 m up a ladder. How much potential energy does she gain?",
     "Describe the energy changes when you drop a ball.", "True or false: a moving object always has more energy than a still one."])}
</section>

<section class="page" dir="rtl" lang="ar"><h1>الوحدة الثالثة: الطقس والمناخ</h1>
<p>يتغيّر الطقس من يومٍ إلى آخر، وأحيانًا من ساعةٍ إلى أخرى. سنتعرّف في هذه الوحدة على الكُتَلِ الهوائيّة التي تجلب الحرّ والبرد،
وعلى الأدوات التي يستخدمها الراصدون الجويّون لقياس عناصر الطقس.</p>
<h3>في هذه الوحدة</h3>{ol(OUTLINE[2][1])}</section>

<section class="page" dir="rtl" lang="ar"><h2>الدرس 3.1 الكتل الهوائية والجبهات</h2>
<p>الكتلة الهوائية جسمٌ ضخمٌ من الهواء تتشابه أجزاؤه في درجة الحرارة والرطوبة. تتكوّن الكتلة الهوائية عندما يبقى الهواء فوق منطقةٍ
واحدةٍ مدّةً طويلة، فيكتسب صفاتها: فالهواء الذي يستقرّ فوق محيطٍ دافئٍ يصبح دافئًا ورطبًا، والهواء الذي يستقرّ فوق يابسةٍ باردةٍ يصبح باردًا وجافًّا.</p>
<div class="box"><b>مصطلح – الكُتلةُ الهوائيّة:</b> حجمٌ كبيرٌ من الهواء متجانسٌ تقريبًا في درجة حرارته ورطوبته.</div>
<h3>أنواع الكتل الهوائية</h3>
{table(["النوع", "مكان التكوّن", "صفاته"], [["قطبية قارية", "فوق يابسة باردة", "باردة وجافة"], ["قطبية بحرية", "فوق محيط بارد", "باردة ورطبة"], ["مدارية قارية", "فوق صحراء حارة", "حارة وجافة"], ["مدارية بحرية", "فوق محيط دافئ", "دافئة ورطبة"]])}
<p>عندما تلتقي كتلتان هوائيتان مختلفتان لا تختلطان بسهولة، بل يتكوّن بينهما حدٌّ يُسمّى الجبهة الهوائية. وغالبًا ما يصاحب الجبهاتِ تكوّنُ الغيوم وسقوطُ الأمطار.</p>
{fig(FRONTS, "شكل 3.1 جبهة هوائية بين هواء بارد وهواء دافئ.")}
<h3>تمارين</h3>
{ol(["ما المقصود بالكتلة الهوائية؟", "صف صفات كتلة هوائية تكوّنت فوق محيط دافئ.", "لماذا يكثر سقوط المطر عند الجبهات الهوائية؟"])}
</section>

<section class="page" dir="rtl" lang="ar"><h2>الدرس 3.2 أدوات الرصد الجوي</h2>
<p>يقيس الراصدون الجويّون عناصر الطقس عدّة مرّاتٍ في اليوم، ثم يرسلون القراءات إلى مراكز الأرصاد لتُستخدم في التنبؤ بالطقس.
لكل عنصرٍ من عناصر الطقس أداةٌ خاصّةٌ تقيسه.</p>
{table(["الأداة", "ما تقيسه", "وحدة القياس"], [["ميزان الحرارة", "درجة حرارة الهواء", "درجة سلسيوس"], ["البارومتر", "الضغط الجوي", "هكتوباسكال"], ["مقياس المطر", "كمية الأمطار", "مليمتر"], ["دوّارة الرياح", "اتجاه الرياح", "الاتجاهات الجغرافية"], ["الأنيمومتر", "سرعة الرياح", "كيلومتر في الساعة"]])}
<div class="box"><b>مصطلح – الرصد الجوي:</b> قياس عناصر الطقس وتسجيلها بانتظامٍ في أوقاتٍ محدّدة.</div>
<h3>نشاط: صنع مقياس مطر بسيط</h3>
<p>اقطع الجزء العلوي من قارورةٍ بلاستيكيةٍ شفّافة، واقلبه داخل القارورة ليصبح قِمعًا. ألصق مسطرةً على جانب القارورة، وضعها في مكانٍ
مكشوفٍ بعيدٍ عن الأشجار، ثم سجّل ارتفاع الماء كل يوم في الساعة نفسها.</p>
<h3>تمارين</h3>
{ol(["ما الأداة التي تقيس الضغط الجوي؟", "لماذا نضع مقياس المطر بعيدًا عن الأشجار والمباني؟"])}
</section>

<section class="page" dir="rtl" lang="ar"><h2>أسئلة الوحدة الثالثة</h2>
{ol(["اختر الإجابة الصحيحة: تتكوّن الكتلة القطبية البحرية فوق: (أ) صحراء حارة (ب) محيط بارد (ج) يابسة باردة",
     "صح أم خطأ: الأنيمومتر يقيس اتجاه الرياح.", "اذكر أداتين من أدوات الرصد الجوي وما تقيسه كلٌّ منهما.",
     "فكّر: كيف يساعد التنبؤ بالطقس المزارعين؟"])}
</section>

<section class="page"><h2>Glossary · مسرد المصطلحات</h2>
{table(["English", "العربية", "Meaning"], [
    ["Magnification", "التكبير", "How many times larger an image appears"], ["Compound microscope", "المجهر المركّب", "A microscope with two lenses"],
    ["Cell", "الخلية", "Basic unit of living things"], ["Nucleus", "النواة", "Controls the cell's activities"],
    ["Cell membrane", "الغشاء الخلوي", "Controls what enters and leaves"], ["Mitosis", "الانقسام المتساوي", "Division into two identical cells"],
    ["Kinetic energy", "الطاقة الحركية", "Energy of motion"], ["Potential energy", "طاقة الوضع", "Stored energy due to height"],
    ["Air mass", "الكتلة الهوائية", "A large body of similar air"], ["Weather front", "الجبهة الهوائية", "Boundary between air masses"],
    ["Barometer", "البارومتر", "Measures air pressure"]])}
</section>

<section class="page"><div class="sheet"><h2>Activity Sheet: Observing Onion Cells</h2>
<p>Name: ______________________ Class: ________ Date: ____________</p>
{ol(["Peel a thin layer of skin from the inside of an onion.", "Place it flat on a glass slide with one drop of iodine solution.",
     "Lower a cover slip gently so no air bubbles are trapped.", "Observe at 40x, then at 100x. Draw what you see in the box below."])}
<div style="border:1px solid #333;height:190pt;margin:10pt 0"></div>
<p>At which magnification could you see the nucleus clearly? ______________________</p></div></section>
</body></html>"""


OUTLINE = [
    ("Unit 1: The Cell and Life", ["Lesson 1.1 Microscopes: A Window on a Tiny World", "Lesson 1.2 Inside the Cell", "Lesson 1.3 How Cells Divide"]),
    ("Unit 2: Energy in Motion", ["Lesson 2.1 Kinetic Energy", "Lesson 2.2 Potential Energy", "Lesson 2.3 Conservation of Energy"]),
    ("الوحدة الثالثة: الطقس والمناخ", ["الدرس 3.1 الكتل الهوائية والجبهات", "الدرس 3.2 أدوات الرصد الجوي"]),
]

# ----------------------------------------------------------------------------- build


def find_browser() -> str:
    candidates = [os.environ.get("CHROME_PATH", ""), shutil.which("chrome") or "", shutil.which("msedge") or "",
                  r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for c in candidates:
        if c and Path(c).exists():
            return c
    raise SystemExit("Chrome/Edge not found: set CHROME_PATH")


def print_pdf(html: str, out: Path, browser: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "book.html"
        src.write_text(html, encoding="utf-8")
        subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={out}", src.as_uri()],
                       check=True, capture_output=True, timeout=120)


def label_for(index: int) -> str:
    roman = ["i", "ii", "iii", "iv", "v"]
    return roman[index] if index < FRONT_PAGES else str(index - FRONT_PAGES + 1)


def heading_pages(pdf: Path) -> dict[str, str]:
    """Where each TOC entry landed in the first print (as a large-font heading), as printed page labels."""
    titles = [u for u, _ in OUTLINE] + [l for _, ls in OUTLINE for l in ls] + ["Glossary · مسرد المصطلحات", "Activity Sheet: Observing Onion Cells"]
    norm = lambda t: re.sub(r"[^\w]", "", t)  # noqa: E731  (drops spaces/punctuation that extraction may shift)
    doc, found = pymupdf.open(pdf), {}
    for i, page in enumerate(doc):
        big = "".join(s["text"] for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"] if s["size"] >= 14)
        for t in titles:
            if t not in found and i >= FRONT_PAGES and norm(t) in norm(big):
                found[t] = label_for(i)
    doc.close()
    return found


def main() -> None:
    browser = find_browser()
    with tempfile.TemporaryDirectory() as tmp:
        draft = Path(tmp) / "draft.pdf"
        print_pdf(build_html({}), draft, browser)
        pages = heading_pages(draft)
        final = Path(tmp) / "final.pdf"
        print_pdf(build_html(pages), final, browser)

        doc = pymupdf.open(final)
        for i, page in enumerate(doc):
            if i:  # footer on every page but the cover
                page.insert_text((page.rect.width / 2 - 70, page.rect.height - 28), f"{TITLE}  ·  {label_for(i)}", fontsize=8.5, fontname="helv", color=(0.35, 0.35, 0.35))
        # Simulate a scanned worksheet: replace the last page with a greyscale bitmap of itself (no text layer).
        last = doc[-1]
        pix = last.get_pixmap(dpi=110, colorspace=pymupdf.csGRAY)
        rect = last.rect
        doc.delete_page(-1)
        doc.new_page(width=rect.width, height=rect.height).insert_image(rect, pixmap=pix)
        doc.set_page_labels([{"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1}, {"startpage": FRONT_PAGES, "prefix": "", "style": "D", "firstpagenum": 1}])
        doc.set_metadata({"title": TITLE, "subject": "Grade 8 Science (original demo textbook)", "author": "Grids AI Engine demo content",
                          "keywords": "science, grade 8, cells, energy, weather, bilingual", "creator": "make_demo_book.py"})
        doc.save(OUT, garbage=3, deflate=True)
        doc.close()  # Windows keeps the temp file locked otherwise
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB, {len(pymupdf.open(OUT))} pages); TOC: {pages}")


if __name__ == "__main__":
    main()
