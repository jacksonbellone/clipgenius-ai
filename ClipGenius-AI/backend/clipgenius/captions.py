"""Animated caption rendering.

Captions are drawn with Pillow into transparent PNG images, one per visual
state (each word becoming active, plus a few in-between frames for the pop or
fade animation). FFmpeg plays them back with the concat demuxer and overlays
them in a single pass. This works with any FFmpeg build (no libass needed).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIRS = [Path("/System/Library/Fonts/Supplemental"), Path("/System/Library/Fonts"),
             Path("/Library/Fonts"), Path.home() / "Library/Fonts"]


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    description: str
    fonts: tuple
    size: int  # px at a 1080 px short edge
    upper: bool
    fill: str
    stroke: str
    stroke_w: int
    active_fill: str
    active_bg: str | None = None
    anim: str = "pop"  # pop | fade | none
    words_per_page: int = 3
    karaoke: bool = False
    glow: str | None = None
    shadow: bool = False


TEMPLATES: dict[str, Template] = {t.id: t for t in [
    Template("bold_pop", "Bold Pop", "Big uppercase words, active word pops in yellow",
             ("Arial Black.ttf", "Impact.ttf", "Arial Bold.ttf"), 92, True, "#FFFFFF", "#000000", 9,
             "#FFE600", anim="pop", words_per_page=3),
    Template("boxed", "Highlight Box", "Active word sits on a coloured box",
             ("Arial Bold.ttf", "Helvetica.ttc"), 80, True, "#FFFFFF", "#000000", 6,
             "#FFFFFF", active_bg="#7C5CFF", anim="pop", words_per_page=4),
    Template("karaoke", "Karaoke", "Words fill with colour as they are spoken",
             ("Arial Rounded Bold.ttf", "Arial Bold.ttf"), 76, False, "#FFFFFF", "#000000", 7,
             "#39FF88", anim="none", words_per_page=6, karaoke=True),
    Template("neon", "Neon Glow", "Glowing cyan text, magenta active word",
             ("Futura.ttc", "Arial Rounded Bold.ttf", "Arial Bold.ttf"), 88, True, "#7DF9FF", "#0A0A1A", 4,
             "#FF4FD8", anim="pop", words_per_page=3, glow="#00E5FF"),
    Template("minimal", "Minimal", "Clean sentence-case subtitles that fade in",
             ("Avenir Next.ttc", "Helvetica.ttc", "Arial.ttf"), 64, False, "#FFFFFF", "#000000", 0,
             "#FFFFFF", anim="fade", words_per_page=7, shadow=True),
]}


def template_list() -> list[dict]:
    return [{"id": t.id, "name": t.name, "description": t.description} for t in TEMPLATES.values()]


_font_cache: dict = {}


def load_font(names: tuple, size: int) -> ImageFont.FreeTypeFont:
    key = (names, size)
    if key in _font_cache:
        return _font_cache[key]
    for name in names:
        for d in FONT_DIRS:
            p = d / name
            if p.exists():
                try:
                    f = ImageFont.truetype(str(p), size=size, index=0)
                    _font_cache[key] = f
                    return f
                except OSError:
                    continue
    f = ImageFont.load_default(size=size)
    _font_cache[key] = f
    return f


def paginate(words: list[dict], per_page: int, max_gap: float = 0.6) -> list[list[dict]]:
    pages: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if cur and (len(cur) >= per_page or w["s"] - cur[-1]["e"] > max_gap
                    or re.search(r"[.!?]$", cur[-1]["w"])):
            pages.append(cur)
            cur = []
        cur.append(w)
    if cur:
        pages.append(cur)
    return pages


def _display(word: str, tpl: Template) -> str:
    w = word.strip()
    if tpl.upper:
        w = w.upper()
        w = re.sub(r"[.,;:]+$", "", w)  # uppercase styles look cleaner without trailing punctuation
    return w


class CaptionRenderer:
    def __init__(self, template_id: str, width: int, height: int, position: str = "lower"):
        self.tpl = TEMPLATES.get(template_id, TEMPLATES["bold_pop"])
        self.W, self.H = width, height
        unit = min(width, height) / 1080
        self.font_size = max(18, int(self.tpl.size * unit))
        self.font = load_font(self.tpl.fonts, self.font_size)
        self.stroke_w = max(0, int(round(self.tpl.stroke_w * unit)))
        self.band_h = int(self.font_size * 3.6)
        centre = {"upper": 0.22, "middle": 0.5, "lower": 0.72}.get(position, 0.72)
        self.band_y = int(min(height - self.band_h, max(0, centre * height - self.band_h / 2)))
        self.max_line_w = int(width * 0.86)
        self.space = self.font.getlength(" ")

    def _layout(self, texts: list[str]) -> list[list[tuple[int, str, float]]]:
        lines: list[list[tuple[int, str, float]]] = [[]]
        line_w = 0.0
        for i, t in enumerate(texts):
            w = self.font.getlength(t)
            if lines[-1] and line_w + self.space + w > self.max_line_w:
                lines.append([])
                line_w = 0.0
            line_w += (self.space if lines[-1] else 0) + w
            lines[-1].append((i, t, w))
        return lines

    def render(self, page: list[dict], active: int, scale: float = 1.0, alpha: float = 1.0) -> Image.Image:
        tpl = self.tpl
        img = Image.new("RGBA", (self.W, self.band_h), (0, 0, 0, 0))
        texts = [_display(w["w"], tpl) for w in page]
        lines = self._layout(texts)
        line_h = int(self.font_size * 1.22)
        total_h = line_h * len(lines)
        y0 = (self.band_h - total_h) // 2
        glow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0)) if tpl.glow else None
        shadow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0)) if tpl.shadow else None
        draw = ImageDraw.Draw(img)
        for li, line in enumerate(lines):
            lw = sum(w for _, _, w in line) + self.space * (len(line) - 1)
            x = (self.W - lw) / 2
            y = y0 + li * line_h
            for idx, text, w in line:
                is_active = idx == active
                spoken = tpl.karaoke and idx <= active
                colour = tpl.active_fill if (is_active or spoken) else tpl.fill
                s = scale if is_active else 1.0
                font = self.font if s == 1.0 else load_font(tpl.fonts, max(10, int(self.font_size * s)))
                fw = font.getlength(text)
                cx = x + w / 2
                tx = cx - fw / 2
                ty = y + (self.font_size - font.size) / 2
                if is_active and tpl.active_bg:
                    pad = self.font_size * 0.18
                    bbox = draw.textbbox((tx, ty), text, font=font)
                    draw.rounded_rectangle((bbox[0] - pad, bbox[1] - pad * 0.7, bbox[2] + pad, bbox[3] + pad * 0.7),
                                           radius=int(pad), fill=tpl.active_bg)
                if glow_layer is not None:
                    ImageDraw.Draw(glow_layer).text((tx, ty), text, font=font,
                                                    fill=tpl.active_fill if is_active else tpl.glow,
                                                    stroke_width=max(2, self.stroke_w * 2),
                                                    stroke_fill=tpl.active_fill if is_active else tpl.glow)
                if shadow_layer is not None:
                    off = max(2, self.font_size // 18)
                    ImageDraw.Draw(shadow_layer).text((tx + off, ty + off), text, font=font, fill=(0, 0, 0, 200))
                draw.text((tx, ty), text, font=font, fill=colour,
                          stroke_width=self.stroke_w if self.stroke_w else 0, stroke_fill=tpl.stroke)
                x += w + self.space
        if glow_layer is not None:
            glow = glow_layer.filter(ImageFilter.GaussianBlur(self.font_size / 6))
            img = Image.alpha_composite(glow, img)
        if shadow_layer is not None:
            sh = shadow_layer.filter(ImageFilter.GaussianBlur(self.font_size / 14))
            img = Image.alpha_composite(sh, img)
        if alpha < 1.0:
            a = img.getchannel("A").point(lambda v: int(v * alpha))
            img.putalpha(a)
        return img


FRAME = 1 / 30


def build_caption_track(words: list[dict], duration: float, template_id: str, width: int, height: int,
                        position: str, workdir: Path) -> tuple[Path | None, int]:
    """Render caption frames and a concat list. Returns (list_path, band_y) or (None, 0) if no words.

    `words` must already be on the output timeline (seconds from clip start,
    after silence removal).
    """
    words = [w for w in words if not w.get("event") and w["e"] > 0 and w["s"] < duration and w["w"].strip()]
    if not words:
        return None, 0
    r = CaptionRenderer(template_id, width, height, position)
    tpl = r.tpl
    workdir.mkdir(parents=True, exist_ok=True)
    blank = workdir / "blank.png"
    Image.new("RGBA", (width, r.band_h), (0, 0, 0, 0)).save(blank)

    entries: list[tuple[Path, float]] = []  # (image, start time)
    n = 0

    def add(img: Image.Image | None, t: float):
        nonlocal n
        if img is None:
            entries.append((blank, t))
            return
        p = workdir / f"c{n:05d}.png"
        img.save(p, compress_level=1)
        n += 1
        entries.append((p, t))

    pages = paginate(words, tpl.words_per_page)
    for pi, page in enumerate(pages):
        page_start = max(0.0, page[0]["s"])
        next_start = pages[pi + 1][0]["s"] if pi + 1 < len(pages) else duration
        page_end = min(next_start, page[-1]["e"] + 0.5, duration)
        if entries and entries[-1][1] < page_start - FRAME:
            pass
        for wi, w in enumerate(page):
            t0 = max(page_start, w["s"]) if wi else page_start
            t1 = page[wi + 1]["s"] if wi + 1 < len(page) else page_end
            if t1 - t0 < FRAME:
                continue
            if tpl.anim == "pop" and t1 - t0 > 4 * FRAME:
                add(r.render(page, wi, 0.82), t0)
                add(r.render(page, wi, 1.12), t0 + 2 * FRAME)
                add(r.render(page, wi, 1.0), t0 + 4 * FRAME)
            elif tpl.anim == "fade" and wi == 0 and t1 - t0 > 5 * FRAME:
                add(r.render(page, -1 if not tpl.karaoke else wi, 1.0, 0.35), t0)
                add(r.render(page, -1, 1.0, 0.7), t0 + 2 * FRAME)
                add(r.render(page, -1, 1.0), t0 + 4 * FRAME)
            elif tpl.anim == "fade":
                if wi == 0:
                    add(r.render(page, -1), t0)
            else:
                add(r.render(page, wi), t0)
        add(None, page_end)

    # Sort and write concat list with durations; the image shown before the first caption is blank.
    entries.sort(key=lambda e: e[1])
    timeline = [(blank, 0.0)] + [e for e in entries if e[1] < duration]
    list_path = workdir / "captions.txt"
    with open(list_path, "w", encoding="utf-8") as f:
        for i, (img, t) in enumerate(timeline):
            t_next = timeline[i + 1][1] if i + 1 < len(timeline) else duration
            d = t_next - t
            if d < 0.001:
                continue
            f.write(f"file '{_escape(img)}'\nduration {d:.4f}\n")
        f.write(f"file '{_escape(blank)}'\n")  # concat demuxer needs the last file repeated
    return list_path, r.band_y


def _escape(p: Path) -> str:
    return str(p).replace("'", "'\\''")


def render_sample(template_id: str, width: int = 1080, height: int = 1920) -> Image.Image:
    """Static preview image for the template picker: two short words, the second one active."""
    r = CaptionRenderer(template_id, width, height)
    page = [{"w": "Go", "s": 0.0, "e": 0.3}, {"w": "viral", "s": 0.4, "e": 0.8}]
    return r.render(page, 1)
