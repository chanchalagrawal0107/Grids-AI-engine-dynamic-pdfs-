"""Scene rendering (Recording 2, step ⑥): Pillow frames -> FFmpeg segment per scene -> MP4 + SRT/VTT. Dialogues -> MP3.

A frame is drawn for every spoken word (karaoke caption), then the frames are timed with the word marks and
encoded with the scene's narration. Each scene is its own segment, so one failed scene re-renders alone (PDF-12).
Arabic is shaped word by word (arabic-reshaper + python-bidi) and laid out right to left; words never join across
a space, so per-word shaping is exact and needs no system text-layout library.
"""
import math
import os
import re
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ASPECTS = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (960, 960)}
FPS = 25
TAIL_MS = 600  # breath after each scene's narration
GAP_MS = 350  # pause between dialogue turns
C = {"bg": "#fbf6ea", "surface": "#fffdf7", "ink": "#1e1a16", "muted": "#6b6259", "line": "#e7dfcf", "red": "#9b2c2c",
     "green": "#3e6b4f", "green_bg": "#d2ecd7", "yellow": "#f6c945"}
KIND = {"start": ("#9b2c2c", "#f9d3cd"), "image": ("#a63d33", "#f9d3cd"), "word": ("#2f5a88", "#d3e3f4"),
        "question": ("#a8740f", "#fbe5a6"), "end": ("#3b7a4b", "#d2ecd7")}
TEXT = {
    "en": {"start": "Lesson", "image": "From the book · page {p}", "word": "Word", "question": "Question", "end": "Summary", "learned": "What did we learn?",
           "book": "Book overview"},
    "ar": {"start": "الدرس", "image": "من الكتاب · صفحة {p}", "word": "كلمة", "question": "سؤال", "end": "الخلاصة", "learned": "ماذا تعلّمنا؟",
           "book": "نظرة على الكتاب"},
}
_ARABIC = re.compile(r"[؀-ۿݐ-ݿﭐ-﻿]")


class RenderError(Exception):
    pass


# ----------------------------------------------------------------------------- ffmpeg


def ffmpeg(*args: str) -> None:
    if not shutil.which("ffmpeg"):
        raise RenderError("FFmpeg is not installed or not on PATH")
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True)
    if r.returncode:
        raise RenderError(f"ffmpeg failed: {r.stderr.decode('utf-8', 'replace')[-300:]}")


def probe_ms(path: Path) -> int:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    if r.returncode or not r.stdout.strip():
        raise RenderError(f"cannot read the duration of {path.name}")
    return int(float(r.stdout.strip()) * 1000)


# ----------------------------------------------------------------------------- text


FONTS = [os.environ.get("STUDIO_FONT", ""), "C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/TTF/DejaVuSans.ttf", "/Library/Fonts/Arial Unicode.ttf"]
BOLD = [os.environ.get("STUDIO_FONT_BOLD", ""), "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf", "/Library/Fonts/Arial Unicode.ttf"]


@lru_cache(maxsize=64)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in BOLD if bold else FONTS:
        if path and Path(path).exists():
            return ImageFont.truetype(path, size)
    raise RenderError("No font with Arabic glyphs found; set STUDIO_FONT to a .ttf file (e.g. DejaVuSans or Arial)")


@lru_cache(maxsize=4096)
def visual(word: str) -> str:
    """Display form of one word: Arabic letters joined and ordered right to left."""
    if not _ARABIC.search(word):
        return word
    import arabic_reshaper
    from bidi.algorithm import get_display  # the pure-Python algorithm mirrors brackets correctly

    return get_display(arabic_reshaper.ArabicReshaper(configuration={"delete_harakat": False}).reshape(word))


def is_rtl(text: str) -> bool:
    return len(_ARABIC.findall(text)) > len(re.findall(r"[A-Za-z]", text))


def layout(words: list[str], f, width: int) -> list[list[int]]:
    """Greedy line breaking; returns word indexes per line."""
    lines, cur, w = [], [], 0.0
    space = f.getlength(" ")
    for i, word in enumerate(words):
        lw = f.getlength(visual(word))
        if cur and w + space + lw > width:
            lines.append(cur)
            cur, w = [], 0.0
        w += (space if cur else 0) + lw
        cur.append(i)
    if cur:
        lines.append(cur)
    return lines


def draw_text(d: ImageDraw.ImageDraw, text: str, box: tuple[int, int, int, int], size: int, *, bold=False, color=C["ink"], center=False,
              max_lines=4, highlight: int | None = None, words: list[str] | None = None) -> int:
    """Wrapped text in box (x0, y0, x1, y1), right to left for Arabic. Returns the height used."""
    words = words if words is not None else text.split()
    f = font(size, bold)
    while True:  # shrink until it fits the line budget
        lines = layout(words, f, box[2] - box[0])
        if len(lines) <= max_lines or size <= 18:
            break
        size = int(size * 0.88)
        f = font(size, bold)
    lines = lines[:max_lines]
    rtl, space, line_h = is_rtl(" ".join(words)), f.getlength(" "), int(size * 1.45)
    y = box[1]
    for line in lines:
        widths = [f.getlength(visual(words[i])) for i in line]
        total = sum(widths) + space * (len(line) - 1)
        x = (box[0] + box[2] + total) / 2 if center and rtl else (box[0] + box[2] - total) / 2 if center else box[2] if rtl else box[0]
        for i, w in zip(line, widths):
            x0 = x - w if rtl else x
            if i == highlight:
                d.rounded_rectangle((x0 - 6, y - 2, x0 + w + 6, y + size * 1.25), radius=8, fill=C["yellow"])
            d.text((x0, y), visual(words[i]), font=f, fill=color)
            x = x0 - space if rtl else x + w + space
        y += line_h
    return y - box[1]


def cues(words: list[str], width: int, size: int, lines: int = 2) -> list[tuple[int, int]]:
    """Caption pages: (first word, end word) ranges that fit `lines` lines."""
    f, out, start = font(size), [], 0
    while start < len(words):
        end = start + 1
        while end < len(words) and len(layout(words[start:end + 1], f, width)) <= lines:
            end += 1
        out.append((start, end))
        start = end
    return out


# ----------------------------------------------------------------------------- Teacher Hala (same original design as the web avatar)


@lru_cache(maxsize=8)
def hala(size: int, talking: bool) -> Image.Image:
    s = 4 * size / 100  # draw at 4x, then downscale for smooth edges
    im = Image.new("RGBA", (int(100 * s), int(100 * s)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    e = lambda x0, y0, x1, y1, **kw: d.ellipse([x0 * s, y0 * s, x1 * s, y1 * s], **kw)  # noqa: E731
    e(2, 2, 98, 98, fill="#fdf3dc", outline=C["ink"], width=int(3 * s))
    e(15, 10, 85, 96, fill=C["red"])
    e(25, 26, 75, 82, fill="#f2c9a5")
    d.chord([24 * s, 22 * s, 76 * s, 62 * s], 180, 360, fill=C["red"])
    e(35.8, 44.2, 42.2, 51.8, fill="#2b1d16")
    e(57.8, 44.2, 64.2, 51.8, fill="#2b1d16")
    e(29, 54, 37, 62, fill="#f7b8b0")
    e(63, 54, 71, 62, fill="#f7b8b0")
    if talking:
        e(44, 60.5, 56, 69.5, fill="#7a2e22")
    else:
        d.arc([41 * s, 57 * s, 59 * s, 69 * s], 20, 160, fill="#7a2e22", width=int(2.6 * s))
    return im.resize((size, size), Image.LANCZOS)


# ----------------------------------------------------------------------------- scenes


def _fit(img: Image.Image, w: int, h: int) -> Image.Image:
    img = img.convert("RGB")
    r = min(w / img.width, h / img.height)
    return img.resize((max(1, int(img.width * r)), max(1, int(img.height * r))), Image.LANCZOS)


def _chip(d, text: str, x: int, y: int, fg: str, bg: str, rtl: bool, size: int = 24) -> None:
    f = font(size, True)
    shown = " ".join(visual(w) for w in (text.split()[::-1] if rtl else text.split()))
    w = f.getlength(shown)
    x0 = x - w - 32 if rtl else x
    d.rounded_rectangle((x0, y, x0 + w + 32, y + size + 18), radius=(size + 18) // 2, fill=bg, outline=fg, width=3)
    d.text((x0 + 16, y + 7), shown, font=f, fill=fg)


def base_frame(scene: dict, media: dict, size: tuple[int, int], revealed: bool = False) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """Everything except the caption. Returns the image and the caption box."""
    W, H = size
    lang, kind, data = media["lang"], scene["kind"], scene["data"]
    rtl, T = lang == "ar", TEXT[lang]
    fg, bg = KIND.get(kind, KIND["image"])
    im = Image.new("RGB", size, C["bg"])
    d = ImageDraw.Draw(im)
    m = int(min(W, H) * 0.05)
    landscape = W > H
    # header: media title, then the scene chip under it at the start edge
    draw_text(d, media["title"], (m, m // 2 + 6, W - m, m // 2 + 40), 24, color=C["muted"], max_lines=1)
    chip = T["image"].format(p=data.get("page_label", "")) if kind == "image" else T.get(kind, "")
    if chip:
        _chip(d, chip, W - m if rtl else m, m // 2 + 46, fg, bg, rtl)
    cap_h = int(H * (0.2 if landscape else 0.16))
    cap = (m + 110, H - m - cap_h, W - m, H - m) if not rtl else (m, H - m - cap_h, W - m - 110, H - m)
    top, bottom = m + 100, cap[1] - m // 2
    area = (m, top, W - m, bottom)
    cw, ch = area[2] - area[0], area[3] - area[1]

    if kind == "start":
        y = top + ch // 6
        y += draw_text(d, data.get("title", ""), (m * 2, y, W - m * 2, bottom), 64 if landscape else 56, bold=True, center=True, max_lines=3)
        if data.get("subtitle"):
            y += 20 + draw_text(d, data["subtitle"], (m * 2, y + 20, W - m * 2, bottom), 30, color=C["muted"], center=True, max_lines=2)
        if bottom - y > 80:  # Hala under the title, never over it
            big = hala(min(220, bottom - y - 16), False)
            im.paste(big, ((W - big.width) // 2, bottom - big.height), big)
    elif kind == "image":
        src = data.get("image_path")
        if src and Path(src).exists():
            pic = _fit(Image.open(src), cw - 12, ch - 12)
            x, y = area[0] + (cw - pic.width) // 2, area[1] + (ch - pic.height) // 2
            d.rounded_rectangle((x - 6, y - 6, x + pic.width + 6, y + pic.height + 6), radius=14, fill=C["surface"], outline=C["ink"], width=3)
            im.paste(pic, (x, y))
    elif kind == "word":
        card = (area[0] + cw // 10, area[1] + ch // 8, area[2] - cw // 10, area[3] - ch // 8)
        d.rounded_rectangle(card, radius=24, fill=bg, outline=C["ink"], width=3)
        y = card[1] + 30
        y += draw_text(d, data.get("term", ""), (card[0] + 30, y, card[2] - 30, card[3]), 72, bold=True, color=fg, center=True, max_lines=2)
        draw_text(d, data.get("meaning", ""), (card[0] + 40, y + 16, card[2] - 40, card[3] - 20), 34, center=True, max_lines=4)
    elif kind == "question":
        y = area[1] + 10
        y += draw_text(d, data.get("question", ""), (area[0], y, area[2], area[3]), 40, bold=True, max_lines=3) + 20
        opts = data.get("options", [])
        oh = min(90, (area[3] - y) // max(1, len(opts)) - 14)
        for i, opt in enumerate(opts):
            right = revealed and i == data.get("answer")
            box = (area[0] + 20, y, area[2] - 20, y + oh)
            d.rounded_rectangle(box, radius=18, fill=C["green_bg"] if right else C["surface"], outline=C["green"] if right else C["ink"], width=4 if right else 2)
            pad = 24 + (44 if right else 0)  # room for a drawn tick (common fonts lack the ✓ glyph)
            text_box = (box[0] + 24, box[1] + (oh - 44) // 2, box[2] - pad, box[3]) if rtl else (box[0] + pad, box[1] + (oh - 44) // 2, box[2] - 24, box[3])
            if right:
                cx, cy = (box[2] - 40 if rtl else box[0] + 40), (box[1] + box[3]) // 2
                d.line([(cx - 12, cy), (cx - 3, cy + 10), (cx + 14, cy - 12)], fill=C["green"], width=6, joint="curve")
            draw_text(d, opt, text_box, 32, bold=right, color=C["green"] if right else C["ink"], max_lines=1)
            y += oh + 14
    elif kind == "end":
        y = area[1]
        y += draw_text(d, T["learned"], (area[0], y, area[2], area[3]), 48, bold=True, color=fg, center=True, max_lines=1) + 18
        points = data.get("points", [])[:5]
        size_pt = 30 if landscape else 28
        for p in points:
            if y > area[3] - size_pt:
                break
            bullet_x = area[2] - 14 if rtl else area[0] + 14
            d.ellipse((bullet_x - 7, y + 12, bullet_x + 7, y + 26), fill=fg)
            y += draw_text(d, p, (area[0] + (0 if rtl else 40), y, area[2] - (40 if rtl else 0), area[3]), size_pt, max_lines=2) + 10
    d.rounded_rectangle(cap, radius=20, fill=C["surface"], outline=C["ink"], width=3)
    return im, cap


def render_scene(scene: dict, media: dict, audio: Path, marks: list[dict], duration_ms: int, aspect: str, out: Path) -> int:
    """Encode one scene to `out` (H.264 + AAC). Returns the segment length in ms (frame-rounded)."""
    size = ASPECTS[aspect]
    W, H = size
    text = scene["narration"]
    spans = [(mk["char_start"], mk["char_end"]) for mk in marks]
    words = [text[s:e] for s, e in spans] or text.split()
    reveal_at = scene["data"].get("reveal_char")
    reveal_ms = next((mk["start_ms"] for mk in marks if reveal_at is not None and mk["char_start"] >= reveal_at), None)
    bases = {False: base_frame(scene, media, size, False)}
    if reveal_ms is not None:
        bases[True] = base_frame(scene, media, size, True)
    cap = bases[False][1]
    cap_size = 34 if W > H else 30
    pages = cues(words, cap[2] - cap[0] - 40, cap_size)
    total_ms = duration_ms + TAIL_MS
    length_ms = math.ceil(total_ms * FPS / 1000) * 1000 // FPS
    # frame states: before the first word, then one per word start
    states = [(0, None)] + [(mk["start_ms"], i) for i, mk in enumerate(marks)]
    if marks:
        states.append((marks[-1]["end_ms"] or duration_ms, None))
    rtl = media["lang"] == "ar"
    av_size = cap[3] - cap[1]
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        listing = []
        for k, (t0, wi) in enumerate(states):
            t1 = states[k + 1][0] if k + 1 < len(states) else length_ms
            if t1 <= t0 and k + 1 < len(states):
                continue
            shown = reveal_ms is not None and t0 >= reveal_ms
            im = bases[shown][0].copy()
            d = ImageDraw.Draw(im)
            if not pages:
                page = None
            elif wi is None:  # before the first word / after the last one
                page = pages[0] if t0 == 0 else pages[-1]
            else:
                page = next(p for p in pages if p[0] <= wi < p[1])
            if page:
                draw_text(d, "", (cap[0] + 20, cap[1] + 18, cap[2] - 20, cap[3] - 10), cap_size, words=words[page[0]:page[1]], max_lines=2,
                          highlight=None if wi is None else wi - page[0], center=False)
            av = hala(av_size, wi is not None and wi % 2 == 0)
            im.paste(av, (cap[2] + 10, cap[1]) if rtl else (cap[0] - av_size - 10, cap[1]), av)
            name = f"f{k:04d}.png"
            im.save(Path(tmp) / name, compress_level=1)
            listing += [f"file '{name}'", f"duration {max(t1 - t0, 1) / 1000:.3f}"]
        listing.append(listing[-2])  # concat demuxer: the last frame is listed twice so its duration applies
        (Path(tmp) / "frames.txt").write_text("\n".join(listing), encoding="utf-8")
        ffmpeg("-f", "concat", "-safe", "0", "-i", str(Path(tmp) / "frames.txt"), "-i", str(audio), "-af", "apad", "-t", f"{length_ms / 1000:.3f}",
               "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "96k", "-ar", "44100", "-ac", "1", "-movflags", "+faststart", str(out))
    return length_ms


def concat(segments: list[Path], out: Path) -> None:
    listing = out.with_suffix(".txt")
    listing.write_text("\n".join(f"file '{p.as_posix()}'" for p in segments), encoding="utf-8")
    try:
        ffmpeg("-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", "-movflags", "+faststart", str(out))
    finally:
        listing.unlink(missing_ok=True)


# ----------------------------------------------------------------------------- captions


def _ts(ms: int, sep: str) -> str:
    h, rem = divmod(int(ms), 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def caption_cues(items: list[tuple[int, str, list[dict]]], width: int = 1100, size: int = 34) -> list[tuple[int, int, str]]:
    """(scene offset ms, narration, marks) -> (start, end, text) cues, paged exactly like the burned-in captions."""
    out = []
    for offset, text, marks in items:
        words = [text[mk["char_start"]:mk["char_end"]] for mk in marks]
        for a, b in cues(words, width, size):
            end = marks[b - 1]["end_ms"] or marks[b - 1]["start_ms"] + 400
            out.append((offset + marks[a]["start_ms"], offset + end, " ".join(words[a:b])))
    return out


def srt(cs: list[tuple[int, int, str]]) -> str:
    return "\n".join(f"{i}\n{_ts(a, ',')} --> {_ts(b, ',')}\n{t}\n" for i, (a, b, t) in enumerate(cs, 1))


def vtt(cs: list[tuple[int, int, str]]) -> str:
    return "WEBVTT\n\n" + "\n".join(f"{_ts(a, '.')} --> {_ts(b, '.')}\n{t}\n" for a, b, t in cs)


# ----------------------------------------------------------------------------- dialogue audio


def mix_dialogue(clips: list[Path], out_mp3: Path, peaks_n: int = 240) -> list[float]:
    """Turns joined with a short pause -> MP3. Returns a waveform outline (peaks 0..1) for the player."""
    wav = out_mp3.with_suffix(".wav")
    inputs = [a for c in clips for a in ("-i", str(c))]
    chains = "".join(f"[{i}:a]aresample=24000,aformat=channel_layouts=mono,apad=pad_dur={GAP_MS / 1000}[a{i}];" for i in range(len(clips)))
    ffmpeg(*inputs, "-filter_complex", chains + "".join(f"[a{i}]" for i in range(len(clips))) + f"concat=n={len(clips)}:v=0:a=1[out]",
           "-map", "[out]", str(wav))
    try:
        with wave.open(str(wav)) as w:
            samples = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)
        buckets = np.array_split(np.abs(samples), peaks_n) if len(samples) >= peaks_n else [np.abs(samples)]
        top = max(float(samples.__abs__().max()), 1.0)
        peaks = [round(float(b.max()) / top, 3) if len(b) else 0.0 for b in buckets]
        ffmpeg("-i", str(wav), "-c:a", "libmp3lame", "-b:a", "96k", str(out_mp3))
    finally:
        wav.unlink(missing_ok=True)
    return peaks
