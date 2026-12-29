"""Exports (Recording 3, R3-09): offline website (ZIP), Markdown, structured JSON, the original PDF annotated with what the
engine made, and all images (ZIP). Videos and dialogues are exported as their own MP4/MP3 files (studio).

Everything is rebuilt from the database on request. All generated text placed in HTML is escaped.
"""
import html
import json
import re
import zipfile
from pathlib import Path

import pymupdf

from .pipeline import articles

EXPORTS = {"site.zip": "Offline website (ZIP)", "document.md": "Full text and explanations (Markdown)", "document.json": "Structured content (JSON)",
           "annotated.pdf": "Original PDF, annotated", "images.zip": "All images (ZIP)"}
KIND_RGB = {"video": (0.65, 0.24, 0.2), "listen": (0.18, 0.35, 0.53), "game": (0.23, 0.48, 0.29), "quiz": (0.66, 0.45, 0.06), "dialogue": (0.42, 0.31, 0.63)}


def gather(conn, doc_id: str) -> dict:
    """Everything the engine knows and made for one document (the JSON export, and the source of the others)."""
    one = lambda sql, *a: conn.execute(sql, a).fetchone()  # noqa: E731
    rows = lambda sql, *a: [dict(r) for r in conn.execute(sql, a)]  # noqa: E731
    d = dict(one("SELECT * FROM documents WHERE id = ?", doc_id))
    units = rows("SELECT id, ord, title, start_page, end_page FROM units WHERE document_id = ? ORDER BY ord", doc_id)
    for u in units:
        u["lessons"] = rows("SELECT id, title, start_page, end_page FROM lessons WHERE unit_id = ? ORDER BY ord", u["id"])
    know = {(r["kind"], r["unit_id"]): {**json.loads(r["content"]), "review": r["review"], "lang": r["lang"]} for r in conn.execute("SELECT * FROM knowledge WHERE document_id = ?", (doc_id,))}
    return {
        "document": {k: d[k] for k in ("id", "filename", "title", "title_alt", "subject_en", "subject_ar", "grade", "part", "page_count", "audience")} | {"languages": json.loads(d["languages"] or "[]")},
        "summary": know.get(("summary", None)),
        "outline": units,
        "articles": [{k: a[k] for k in ("number", "label", "title", "page", "page_label")} for a in articles(conn, doc_id)],
        "pages": rows("SELECT page_no AS page, label, lang, summary, text FROM pages WHERE document_id = ? ORDER BY page_no", doc_id),
        "chapters": [{"unit_id": u["id"], "title": u["title"], "explanation": know.get(("article", u["id"])), "mind_map": know.get(("mindmap", u["id"]))} for u in units],
        "explainers": [{"unit_id": r["unit_id"], "kind": r["kind"], "review": r["review"], **json.loads(r["spec"])}
                       for r in conn.execute("SELECT * FROM explainers WHERE document_id = ? AND review != 'rejected'", (doc_id,))],
        "practice": [{"unit_id": r["unit_id"], "origin": r["origin"], "question": r["question"], "options": json.loads(r["options"]), "answer": r["answer"],
                      "explanation": r["explanation"], "pages": json.loads(r["pages"]), "review": r["review"]}
                     for r in conn.execute("SELECT * FROM practice_questions WHERE document_id = ? AND review != 'rejected'", (doc_id,))],
        "activities": [{"id": r["id"], "page": r["page_no"], "kind": r["kind"], "title": r["title"], "bbox": json.loads(r["bbox"]),
                        "content": json.loads(r["content"] or "null"), "review": json.loads(r["meta"]).get("review", "unreviewed")}
                       for r in conn.execute("SELECT * FROM sections WHERE document_id = ? ORDER BY page_no, ord", (doc_id,))
                       if json.loads(r["meta"]).get("review") != "rejected"],
        "media": rows("SELECT id, kind, scope_id, lang, title, status, outputs FROM media WHERE document_id = ? AND status = 'ready'", doc_id),
        "generated_by": "Grids AI Engine. AI-written parts are marked ai_generated in the engine and need teacher review before classroom use.",
    }


# ----------------------------------------------------------------------------- Markdown


def markdown(data: dict) -> str:
    d = data["document"]
    out = [f"# {d['title'] or d['filename']}", ""]
    if data["summary"]:
        out += [data["summary"]["summary"], ""]
    if data["articles"]:
        out += ["## Articles", ""] + [f"- **{a['label']}** {a['title']} (page {a['page_label']})" for a in data["articles"]] + [""]
    pages = {p["page"]: p for p in data["pages"]}
    for u, ch in zip(data["outline"], data["chapters"]):
        out += [f"## {u['title']}", ""]
        e = ch["explanation"]
        if e:
            out += [f"### {e['title']}", "", e.get("intro", ""), ""]
            for s in e["sections"]:
                out += [f"#### {s['heading']}", "", s["body"], "", f"_Pages: {', '.join(str(p) for p in s['pages'])}_", ""]
            if e.get("takeaway"):
                out += [f"> {e['takeaway']}", ""]
        out += ["### Full text", ""]
        for n in range(u["start_page"], u["end_page"] + 1):
            if n in pages and pages[n]["text"].strip():
                out += [f"**Page {pages[n]['label']}**", "", pages[n]["text"], ""]
    return "\n".join(out).strip() + "\n"


# ----------------------------------------------------------------------------- annotated PDF


def annotated_pdf(conn, doc_id: str, source: Path, out: Path) -> None:
    """The original PDF with a box and a note for each activity the engine made, and each cited explainer."""
    pdf = pymupdf.open(source)
    try:
        for r in conn.execute("SELECT page_no, kind, title, bbox, meta FROM sections WHERE document_id = ?", (doc_id,)):
            if json.loads(r["meta"]).get("review") == "rejected":
                continue
            page = pdf[r["page_no"] - 1]
            a = page.add_rect_annot(pymupdf.Rect(*json.loads(r["bbox"])))
            a.set_colors(stroke=KIND_RGB.get(r["kind"], (0.3, 0.3, 0.3)))
            a.set_border(width=1.2, dashes=[3, 2])
            a.set_info(title="Grids AI Engine", content=f"{r['kind'].title()}: {r['title']}")
            a.update()
        for r in conn.execute("SELECT spec FROM explainers WHERE document_id = ? AND review != 'rejected'", (doc_id,)):
            spec = json.loads(r["spec"])
            c = spec["citation"]
            page = pdf[c["page"] - 1]
            note = page.add_text_annot(pymupdf.Point(page.rect.width - 30, 40), f"Interactive explainer ({spec['kind']}): {spec['title']}"
                                       + (f" — {c['article']}" if c["article"] else ""), icon="Comment")
            note.set_info(title="Grids AI Engine")
            note.update()
        pdf.save(out, garbage=3, deflate=True)
    finally:
        pdf.close()


# ----------------------------------------------------------------------------- images


def images_zip(conn, storage, doc: dict, out: Path) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:  # PNGs are already compressed
        for (n,) in conn.execute("SELECT page_no FROM pages WHERE document_id = ? ORDER BY page_no", (doc["id"],)):
            p = storage.page_image(doc["tenant_id"], doc["id"], n, "page")
            if p.exists():
                z.write(p, f"pages/page-{n:03d}.png")
        for sid, n, kind in conn.execute("SELECT id, page_no, kind FROM sections WHERE document_id = ? ORDER BY page_no, ord", (doc["id"],)):
            p = storage.section_image(doc["tenant_id"], doc["id"], sid)
            if p.exists():
                z.write(p, f"sections/page-{n:03d}-{kind}-{sid[:8]}.png")


# ----------------------------------------------------------------------------- offline website

CSS = """body{font-family:"Segoe UI",Tahoma,Arial,sans-serif;background:#fbf6ea;color:#1e1a16;margin:0;line-height:1.7}
main{max-width:860px;margin:auto;padding:1rem 1.2rem 3rem}a{color:#9b2c2c}nav a{margin-inline-end:1rem}
.card{background:#fffdf7;border:2px solid #1e1a16;border-radius:16px;padding:1rem 1.2rem;margin:1rem 0}
.page img{max-width:100%;border:1px solid #ccc}.cite{font-size:.85em;color:#6b6259}details{margin:.4rem 0}
table{border-collapse:collapse}td,th{border:1px solid #888;padding:.2rem .6rem}.ok{color:#3e6b4f;font-weight:600}.warn{color:#9b2c2c;font-weight:600}
input{width:7rem}button{font:inherit;padding:.2rem .8rem;margin:.2rem}"""

JS = """function ev(t,v){if('num'in t)return t.num;if('var'in t)return v[t.var];const a=t.args.map(x=>ev(x,v));
switch(t.op){case'+':return a[0]+a[1];case'-':return a[0]-a[1];case'*':return a[0]*a[1];case'/':return a[1]?a[0]/a[1]:NaN;case'neg':return -a[0];
case'<':return a[0]<a[1];case'<=':return a[0]<=a[1];case'>':return a[0]>a[1];case'>=':return a[0]>=a[1];case'==':return a[0]==a[1];case'!=':return a[0]!=a[1];
case'and':return a.every(Boolean);case'or':return a.some(Boolean);case'min':return Math.min(...a);case'max':return Math.max(...a)}}
document.querySelectorAll('[data-explainer]').forEach(el=>{const s=JSON.parse(el.dataset.explainer),out=el.querySelector('.out');
const vals=()=>Object.fromEntries([...el.querySelectorAll('input')].map(i=>[i.name,+i.value]));
const run=()=>{const v=vals();if(s.kind==='calculator'){const r=ev(s.tree,v);out.textContent=s.result_label+': '+(Math.round(r*100)/100)+' '+s.result_unit}
else if(s.kind==='rule_check'){const hits=s.rules.filter(r=>ev(r.tree,v)).map(r=>r.message);out.className='out '+(hits.length?'warn':'ok');out.textContent=hits.length?hits.join(' · '):(s.ok_message||'OK')}};
el.querySelectorAll('input').forEach(i=>i.addEventListener('input',run));if(s.kind==='calculator'||s.kind==='rule_check')run();
if(s.kind==='decision'){const nodes=Object.fromEntries(s.nodes.map(n=>[n.id,n]));const show=id=>{const n=nodes[id];out.innerHTML='';
const p=document.createElement('p');p.textContent=n.outcome||n.question;out.append(p);
if(n.outcome){const b=document.createElement('button');b.textContent='↺';b.onclick=()=>show(s.start);out.append(b)}
else{for(const [k,lab] of [['yes','✔'],['no','✖']]){const b=document.createElement('button');b.textContent=lab;b.onclick=()=>show(n[k]);out.append(b)}}};show(s.start)}});"""


def _e(x) -> str:
    return html.escape(str(x or ""))


def _page(title: str, body: str, lang: str = "en") -> str:
    return (f'<!doctype html><html lang="{lang}" dir="{"rtl" if lang == "ar" else "ltr"}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{_e(title)}</title><link rel="stylesheet" href="style.css"></head><body><main>{body}</main><script src="explainers.js"></script></body></html>')


def _explainer_html(spec: dict) -> str:
    c = spec["citation"]
    cite = f'<p class="cite">{_e(c["article"]) + " · " if c["article"] else ""}page {_e(c["page_label"])}</p>'
    data = _e(json.dumps(spec, ensure_ascii=False))
    if spec["kind"] in ("calculator", "rule_check"):
        inputs = "".join(f'<label>{_e(i["label"])} <input type="number" name="{_e(i["name"])}" min="{i["min"]}" max="{i["max"]}" value="{i["default"]}"> {_e(i["unit"])}</label><br>'
                         for i in spec["inputs"])
        return f'<div class="card" data-explainer="{data}"><h3>{_e(spec["title"])}</h3>{inputs}<p class="out"></p>{cite}</div>'
    if spec["kind"] == "comparison":
        head = "".join(f"<th>{_e(c_)}</th>" for c_ in spec["columns"])
        rows = "".join("<tr>" + "".join(f"<td>{_e(x)}</td>" for x in r) + "</tr>" for r in spec["rows"])
        return f'<div class="card"><h3>{_e(spec["title"])}</h3><table><tr>{head}</tr>{rows}</table>{cite}</div>'
    return f'<div class="card" data-explainer="{data}"><h3>{_e(spec["title"])}</h3><div class="out"></div>{cite}</div>'


def site_zip(conn, storage, doc: dict, data: dict, out: Path) -> None:
    title = data["document"]["title"] or data["document"]["filename"]
    lang = (data["summary"] or {}).get("lang") or (data["document"]["languages"] or ["en"])[0]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("style.css", CSS)
        z.writestr("explainers.js", JS)
        chapters = "".join(f'<li><a href="chapter-{i + 1}.html">{_e(u["title"])}</a></li>' for i, u in enumerate(data["outline"]))
        arts = "".join(f'<li><b>{_e(a["label"])}</b> {_e(a["title"])} — page {_e(a["page_label"])}</li>' for a in data["articles"])
        media = ""
        for m in data["media"]:
            outputs = json.loads(m["outputs"])
            files = [v["file"] for v in outputs.get("videos", {}).values()][:1] + ([outputs["audio"]["file"]] if "audio" in outputs else [])
            for f in files:
                src = storage.media_dir(doc["tenant_id"], doc["id"], m["id"]) / f
                if src.exists():
                    z.write(src, f"media/{m['id'][:8]}-{f}")
                    tag = "video" if f.endswith(".mp4") else "audio"
                    media += f'<div class="card"><h3>{_e(m["title"])}</h3><{tag} controls src="media/{m["id"][:8]}-{f}" style="max-width:100%"></{tag}></div>'
        summary = f'<p>{_e(data["summary"]["summary"])}</p>' if data["summary"] else ""
        z.writestr("index.html", _page(title, f'<h1>{_e(title)}</h1>{summary}<nav><a href="map.html">Mind map</a></nav>'
                                              f'<h2>Chapters</h2><ol>{chapters}</ol>' + (f"<h2>Articles</h2><ul>{arts}</ul>" if arts else "") + media, lang))
        pages = {p["page"]: p for p in data["pages"]}
        for i, (u, ch) in enumerate(zip(data["outline"], data["chapters"])):
            body = [f'<nav><a href="index.html">⌂</a></nav><h1>{_e(u["title"])}</h1>']
            e = ch["explanation"]
            if e:
                body.append(f'<div class="card"><h2>{_e(e["title"])}</h2><p>{_e(e.get("intro"))}</p>'
                            + "".join(f'<h3>{_e(s["heading"])}</h3><p>{_e(s["body"])}</p><p class="cite">pages {", ".join(str(p) for p in s["pages"])}</p>' for s in e["sections"])
                            + (f'<p><b>{_e(e.get("takeaway"))}</b></p>' if e.get("takeaway") else "") + "</div>")
            body += [_explainer_html(x) for x in data["explainers"] if x["unit_id"] == u["id"]]
            qs = [q for q in data["practice"] if q["unit_id"] == u["id"]]
            if qs:
                body.append('<div class="card"><h2>Practice</h2>' + "".join(
                    f'<details><summary>{_e(q["question"])}</summary><ol type="a">' + "".join(f'<li{" class=ok" if k == q["answer"] else ""}>{_e(o)}</li>' for k, o in enumerate(q["options"]))
                    + f'</ol><p>{_e(q["explanation"])}</p></details>' for q in qs) + "</div>")
            for n in range(u["start_page"], u["end_page"] + 1):
                img = storage.page_image(doc["tenant_id"], doc["id"], n, "page")
                if img.exists():
                    z.write(img, f"pages/page-{n:03d}.png")
                    alt = _e((pages.get(n) or {}).get("summary") or f"Page {n}")
                    body.append(f'<div class="page"><p class="cite">Page {_e((pages.get(n) or {}).get("label", n))}</p><img src="pages/page-{n:03d}.png" alt="{alt}" loading="lazy"></div>')
            z.writestr(f"chapter-{i + 1}.html", _page(u["title"], "".join(body), (e or {}).get("lang") or lang))
        maps = []
        for ch in data["chapters"]:
            m = ch["mind_map"]
            if m:
                ideas = m["ideas"]
                maps.append(f'<div class="card"><h2>{_e(ch["title"])}</h2><ul>' + "".join(f'<li>{_e(x["label"])}</li>' for x in ideas) + "</ul><ul>"
                            + "".join(f'<li>{_e(ideas[r["source"]]["label"])} → {_e(r["label"])} → {_e(ideas[r["target"]]["label"])}</li>' for r in m["relations"]) + "</ul></div>")
        z.writestr("map.html", _page("Mind map", '<nav><a href="index.html">⌂</a></nav><h1>Mind map</h1>' + "".join(maps), lang))


def build(conn, storage, doc: dict, name: str) -> Path:
    """Writes one export into the document's folder and returns its path."""
    out_dir = storage.doc_dir(doc["tenant_id"], doc["id"]) / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / name
    if name == "annotated.pdf":
        annotated_pdf(conn, doc["id"], storage.source_pdf(doc["tenant_id"], doc["id"]), out)
    elif name == "images.zip":
        images_zip(conn, storage, doc, out)
    else:
        data = gather(conn, doc["id"])
        if name == "document.json":
            out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        elif name == "document.md":
            out.write_text(markdown(data), encoding="utf-8", newline="\n")
        else:
            site_zip(conn, storage, doc, data, out)
    return out


def slug(title: str) -> str:
    return re.sub(r"[^\w-]+", "-", title, flags=re.U).strip("-")[:60] or "document"
