"""Animated caption rendering.

Captions are drawn with Pillow into transparent PNG images, one per visual
state (each word becoming active, plus a few in-between frames for the pop or
fade animation). FFmpeg plays them back with the concat demuxer and overlays
them in a single pass. This works with any FFmpeg build (no libass needed).

Every template can be customised per clip (font, size, colours, outline,
position, words per line, uppercase, keyword emphasis). Captions are always
kept inside the platform "safe area" so app buttons and descriptions on
TikTok / Reels / Shorts don't cover them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIRS = [Path("/System/Library/Fonts/Supplemental"), Path("/System/Library/Fonts"),
             Path("/Library/Fonts"), Path.home() / "Library/Fonts"]

# id -> (label, [(file, face index), ...fallbacks])
FONTS: dict[str, tuple[str, list[tuple[str, int]]]] = {
    "arial_black": ("Arial Black", [("Arial Black.ttf", 0), ("Arial Bold.ttf", 0)]),
    "impact": ("Impact", [("Impact.ttf", 0), ("Arial Black.ttf", 0)]),
    "helvetica_bold": ("Helvetica Bold", [("Helvetica.ttc", 1), ("Arial Bold.ttf", 0)]),
    "helvetica_neue": ("Helvetica Neue Bold", [("HelveticaNeue.ttc", 1), ("Helvetica.ttc", 1)]),
    "avenir_heavy": ("Avenir Next Heavy", [("Avenir Next.ttc", 8), ("Arial Bold.ttf", 0)]),
    "avenir": ("Avenir Next Medium", [("Avenir Next.ttc", 5), ("Helvetica.ttc", 0)]),
    "futura": ("Futura Bold", [("Futura.ttc", 2), ("Arial Bold.ttf", 0)]),
    "rounded": ("Arial Rounded Bold", [("Arial Rounded Bold.ttf", 0), ("Arial Bold.ttf", 0)]),
    "arial_bold": ("Arial Bold", [("Arial Bold.ttf", 0), ("Helvetica.ttc", 1)]),
    "verdana": ("Verdana Bold", [("Verdana Bold.ttf", 0), ("Arial Bold.ttf", 0)]),
    "trebuchet": ("Trebuchet Bold", [("Trebuchet MS Bold.ttf", 0), ("Arial Bold.ttf", 0)]),
    "georgia": ("Georgia Bold", [("Georgia Bold.ttf", 0), ("Times New Roman Bold.ttf", 0)]),
    "courier": ("Courier New Bold", [("Courier New Bold.ttf", 0), ("Courier.ttc", 1)]),
    "comic": ("Comic Sans Bold", [("Comic Sans MS Bold.ttf", 0), ("Arial Bold.ttf", 0)]),
}
# Used automatically for scripts the chosen font can't draw (Cyrillic, Greek, Arabic, Hebrew, CJK, ...).
UNICODE_FALLBACK = [("Arial Unicode.ttf", 0), ("Hiragino Sans GB.ttc", 0), ("AppleSDGothicNeo.ttc", 0)]

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    description: str
    font: str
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
    emphasis: bool = True
    emphasis_fill: str = "#FF5C5C"


TEMPLATES: dict[str, Template] = {t.id: t for t in [
    Template("bold_pop", "Bold Pop", "Big uppercase words, active word pops in yellow",
             "arial_black", 92, True, "#FFFFFF", "#000000", 9, "#FFE600", anim="pop", words_per_page=3,
             emphasis_fill="#FF8A3D"),
    Template("boxed", "Highlight Box", "Active word sits on a coloured box",
             "helvetica_bold", 80, True, "#FFFFFF", "#000000", 6, "#FFFFFF", active_bg="#7C5CFF",
             anim="pop", words_per_page=4, emphasis_fill="#FFE600"),
    Template("karaoke", "Karaoke", "Words fill with colour as they are spoken",
             "rounded", 76, False, "#FFFFFF", "#000000", 7, "#39FF88", anim="none", words_per_page=6,
             karaoke=True, emphasis=False),
    Template("neon", "Neon Glow", "Glowing cyan text, magenta active word",
             "futura", 88, True, "#7DF9FF", "#0A0A1A", 4, "#FF4FD8", anim="pop", words_per_page=3,
             glow="#00E5FF", emphasis_fill="#FFE600"),
    Template("minimal", "Minimal", "Clean sentence-case subtitles that fade in",
             "avenir", 64, False, "#FFFFFF", "#000000", 0, "#FFFFFF", anim="fade", words_per_page=7,
             shadow=True, emphasis=False),
    Template("clean_pro", "Clean Pro", "Sentence-case, thin outline, active word in brand blue",
             "helvetica_neue", 72, False, "#FFFFFF", "#000000", 5, "#4FC3FF", anim="none", words_per_page=5,
             emphasis_fill="#FFD84F"),
]}

POSITIONS = {"upper": 0.22, "middle": 0.5, "lower": 0.70}

# Style keys a clip may override, with validators.
STYLE_KEYS = {
    "font": lambda v: v in FONTS,
    "size": lambda v: isinstance(v, (int, float)) and 50 <= v <= 200,  # percent of template size
    "fill": lambda v: isinstance(v, str) and bool(HEX.match(v)),
    "active_fill": lambda v: isinstance(v, str) and bool(HEX.match(v)),
    "stroke": lambda v: isinstance(v, str) and bool(HEX.match(v)),
    "stroke_w": lambda v: isinstance(v, (int, float)) and 0 <= v <= 20,
    "emphasis_fill": lambda v: isinstance(v, str) and bool(HEX.match(v)),
    "emphasis": lambda v: isinstance(v, bool),
    "upper": lambda v: isinstance(v, bool),
    "words_per_page": lambda v: isinstance(v, int) and 1 <= v <= 10,
    "y": lambda v: isinstance(v, (int, float)) and 0.0 <= v <= 1.0,  # custom vertical position
    "box": lambda v: isinstance(v, bool),  # dark translucent box behind each line (readability)
}


def validate_style(style) -> dict:
    """Return a cleaned style dict; raises ValueError naming the bad key."""
    if style is None:
        return {}
    if not isinstance(style, dict):
        raise ValueError("caption_style must be an object")
    out = {}
    for k, v in style.items():
        if v is None:
            continue
        if k not in STYLE_KEYS:
            raise ValueError(f"Unknown caption style option: {k}")
        if isinstance(v, bool) and k not in ("emphasis", "upper", "box"):
            raise ValueError(f"Invalid value for {k}")
        if not STYLE_KEYS[k](v):
            raise ValueError(f"Invalid value for {k}")
        out[k] = v
    return out


def template_list() -> list[dict]:
    return [{"id": t.id, "name": t.name, "description": t.description,
             "defaults": {"font": t.font, "fill": t.fill, "active_fill": t.active_fill, "stroke": t.stroke,
                          "stroke_w": t.stroke_w, "upper": t.upper, "words_per_page": t.words_per_page,
                          "emphasis": t.emphasis, "emphasis_fill": t.emphasis_fill}}
            for t in TEMPLATES.values()]


def font_list() -> list[dict]:
    return [{"id": k, "name": v[0], "available": _font_path(v[1]) is not None} for k, v in FONTS.items()]


def _font_path(cands: list[tuple[str, int]]):
    for name, idx in cands:
        for d in FONT_DIRS:
            p = d / name
            if p.exists():
                return p, idx
    return None


_font_cache: dict = {}


def _load(cands: list[tuple[str, int]], size: int) -> ImageFont.FreeTypeFont:
    key = (tuple(cands), size)
    if key in _font_cache:
        return _font_cache[key]
    f = None
    for name, idx in cands:
        for d in FONT_DIRS:
            p = d / name
            if p.exists():
                try:
                    f = ImageFont.truetype(str(p), size=size, index=idx)
                    break
                except OSError:
                    continue
        if f:
            break
    if f is None:
        f = ImageFont.load_default(size=size)
    _font_cache[key] = f
    return f


def load_font(font_id: str, size: int, text: str = "") -> ImageFont.FreeTypeFont:
    cands = FONTS.get(font_id, FONTS["arial_bold"])[1]
    if text and _needs_unicode(text):
        cands = UNICODE_FALLBACK + cands
    return _load(cands, size)


def _needs_unicode(text: str) -> bool:
    return any(ord(c) > 0x24F and not (0x2000 <= ord(c) <= 0x206F) for c in text)


# ------------------------------------------------------------- keyword emphasis

_EMPH_WORDS = set("""never always secret best worst biggest huge insane crazy amazing incredible
important free money million billion mistake truth problem key only first last everyone nobody
love hate fear shocking stop must exactly literally actually seriously finally success fail failure
win lose rich broke dead real fast instantly simple easy hard impossible""".split())


def mark_keywords(words: list[dict]) -> list[dict]:
    """Flag words worth emphasising: numbers, money/percentages, strong words, emphatic proper nouns."""
    out = []
    for i, w in enumerate(words):
        t = w["w"]
        core = re.sub(r"[^\w%$€£']", "", t)
        low = core.lower()
        key = False
        if re.search(r"\d", core) or "%" in core or re.match(r"^[$€£]", core):
            key = True
        elif low in _EMPH_WORDS:
            key = True
        elif core[:1].isupper() and len(core) > 3 and i > 0 and not re.search(r"[.!?]$", words[i - 1]["w"]) \
                and core.lower() not in ("i'm", "i've", "i'll"):
            key = True  # capitalised mid-sentence: a name or brand
        out.append({**w, "key": key})
    return out


# ------------------------------------------------------------------ pagination

def paginate(words: list[dict], per_page: int, max_gap: float = 0.6, max_chars: int | None = None) -> list[list[dict]]:
    """Group words into short, readable phrases.

    Breaks at sentence ends, pauses, the word limit, a character limit, and at
    commas once a phrase already has 2+ words. Avoids leaving a single short
    word orphaned at the end of a sentence by pulling it onto the current page.
    """
    max_chars = max_chars or per_page * 9
    pages: list[list[dict]] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        if cur:
            chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
            prev = cur[-1]["w"]
            sentence_end = bool(re.search(r"[.!?…]['\"]?$", prev))
            comma = bool(re.search(r"[,;:—–]$", prev)) and len(cur) >= 2
            gap = w["s"] - cur[-1]["e"] > max_gap
            full = len(cur) >= per_page or chars > max_chars
            # keep a one-word sentence tail with its sentence if it fits
            tail = (full and not sentence_end and not gap and re.search(r"[.!?…]$", w["w"])
                    and len(cur) <= per_page and chars <= max_chars * 1.35 and len(w["w"]) <= 6)
            if sentence_end or gap or comma or (full and not tail):
                pages.append(cur)
                cur = []
        cur.append(w)
    if cur:
        pages.append(cur)
    return pages


def resolve(template_id: str, style: dict | None) -> tuple[Template, dict]:
    tpl = TEMPLATES.get(template_id, TEMPLATES["bold_pop"])
    st = validate_style(style or {})
    over = {k: st[k] for k in ("font", "fill", "active_fill", "stroke", "stroke_w", "emphasis_fill",
                                "emphasis", "upper", "words_per_page") if k in st}
    if "stroke_w" in over:
        over["stroke_w"] = int(over["stroke_w"])
    if "size" in st:
        over["size"] = int(tpl.size * st["size"] / 100)
    return replace(tpl, **over), st


def _display(word: str, tpl: Template) -> str:
    w = word.strip()
    if tpl.upper:
        w = w.upper()
        w = re.sub(r"[.,;:]+$", "", w)  # uppercase styles look cleaner without trailing punctuation
    return w


def safe_area(width: int, height: int) -> tuple[float, float, float, float]:
    """(left, right, top, bottom) as fractions of the frame that captions must stay inside.

    Vertical: TikTok/Reels/Shorts overlay the caption/description at the bottom
    (~20%), the action buttons on the right (~13%) and the header at the top.
    """
    if height > width * 1.2:
        return 0.06, 0.87, 0.12, 0.78
    if abs(width - height) < width * 0.2:  # square
        return 0.06, 0.94, 0.08, 0.88
    return 0.05, 0.95, 0.06, 0.92


class CaptionRenderer:
    def __init__(self, template_id: str, width: int, height: int, position: str = "lower",
                 style: dict | None = None):
        self.tpl, self.style = resolve(template_id, style)
        self.W, self.H = width, height
        unit = min(width, height) / 1080
        left, right, top, bottom = safe_area(width, height)
        self.safe = (left, right, top, bottom)
        self.font_size = max(18, int(self.tpl.size * unit))
        self.max_line_w = int(width * (right - left))
        self.font = load_font(self.tpl.font, self.font_size)
        self.stroke_w = max(0, int(round(self.tpl.stroke_w * unit)))
        self.box = bool(self.style.get("box"))
        self.space = self.font.getlength(" ")
        self.line_h = int(self.font_size * 1.22)
        self.band_h = int(self.font_size * 3.6)
        # band position: centre within the safe area, clamped so the whole band stays inside it
        centre = float(self.style["y"]) if "y" in self.style else POSITIONS.get(position, POSITIONS["lower"])
        lo, hi = top * height, bottom * height - self.band_h
        self.band_y = int(min(max(lo, centre * height - self.band_h / 2), max(lo, hi)))
        self.cx = width * (left + right) / 2  # horizontal centre of the safe area

    def _font_for(self, text: str, size: int) -> ImageFont.FreeTypeFont:
        return load_font(self.tpl.font, size, text)

    def _layout(self, texts: list[str], fonts) -> list[list[tuple[int, str, float]]]:
        lines: list[list[tuple[int, str, float]]] = [[]]
        line_w = 0.0
        for i, t in enumerate(texts):
            w = fonts[i].getlength(t)
            if lines[-1] and line_w + self.space + w > self.max_line_w:
                lines.append([])
                line_w = 0.0
            line_w += (self.space if lines[-1] else 0) + w
            lines[-1].append((i, t, w))
        return lines

    def fit_page(self, page: list[dict]) -> bool:
        """True if the page fits in two lines (otherwise the caller should split it)."""
        texts = [_display(w["w"], self.tpl) for w in page]
        fonts = [self._font_for(t, self.font_size) for t in texts]
        return len(self._layout(texts, fonts)) <= 2

    def render(self, page: list[dict], active: int, scale: float = 1.0, alpha: float = 1.0) -> Image.Image:
        tpl = self.tpl
        img = Image.new("RGBA", (self.W, self.band_h), (0, 0, 0, 0))
        texts = [_display(w["w"], tpl) for w in page]
        fonts = [self._font_for(t, self.font_size) for t in texts]
        base_size = self.font_size
        # a single word wider than the safe area (big size, long word): shrink this caption to fit,
        # leaving room for the outline and the pop/keyword scale-up
        widest = max((f.getlength(t) for f, t in zip(fonts, texts)), default=0)
        need = widest * 1.12 + 2 * self.stroke_w
        if need > self.max_line_w:
            base_size = max(12, int(self.font_size * self.max_line_w / need))
            fonts = [self._font_for(t, base_size) for t in texts]
        lines = self._layout(texts, fonts)
        line_h = int(base_size * 1.22)
        total_h = line_h * len(lines)
        y0 = (self.band_h - total_h) // 2
        glow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0)) if tpl.glow else None
        shadow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0)) if tpl.shadow else None
        box_layer = Image.new("RGBA", img.size, (0, 0, 0, 0)) if self.box else None
        draw = ImageDraw.Draw(img)
        for li, line in enumerate(lines):
            lw = sum(w for _, _, w in line) + self.space * (len(line) - 1)
            x = self.cx - lw / 2
            y = y0 + li * line_h
            if box_layer is not None:
                pad = base_size * 0.28
                ImageDraw.Draw(box_layer).rounded_rectangle(
                    (x - pad, y - pad * 0.5, x + lw + pad, y + base_size * 1.08 + pad * 0.5),
                    radius=int(pad), fill=(0, 0, 0, 150))
            for idx, text, w in line:
                is_active = idx == active
                spoken = tpl.karaoke and idx <= active
                keyword = tpl.emphasis and page[idx].get("key")
                if is_active or spoken:
                    colour = tpl.active_fill
                elif keyword:
                    colour = tpl.emphasis_fill
                else:
                    colour = tpl.fill
                s = scale if is_active else 1.0
                if keyword and not tpl.karaoke:
                    s *= 1.06
                font = fonts[idx] if s == 1.0 else self._font_for(text, max(10, int(base_size * s)))
                fw = font.getlength(text)
                cx = x + w / 2
                tx = cx - fw / 2
                ty = y + (base_size - font.size) / 2
                if is_active and tpl.active_bg:
                    pad = base_size * 0.18
                    bbox = draw.textbbox((tx, ty), text, font=font)
                    draw.rounded_rectangle((bbox[0] - pad, bbox[1] - pad * 0.7, bbox[2] + pad, bbox[3] + pad * 0.7),
                                           radius=int(pad), fill=tpl.active_bg)
                if glow_layer is not None:
                    ImageDraw.Draw(glow_layer).text((tx, ty), text, font=font,
                                                    fill=tpl.active_fill if is_active else tpl.glow,
                                                    stroke_width=max(2, self.stroke_w * 2),
                                                    stroke_fill=tpl.active_fill if is_active else tpl.glow)
                if shadow_layer is not None:
                    off = max(2, base_size // 18)
                    ImageDraw.Draw(shadow_layer).text((tx + off, ty + off), text, font=font, fill=(0, 0, 0, 200))
                draw.text((tx, ty), text, font=font, fill=colour,
                          stroke_width=self.stroke_w if self.stroke_w else 0, stroke_fill=tpl.stroke)
                x += w + self.space
        if glow_layer is not None:
            glow = glow_layer.filter(ImageFilter.GaussianBlur(base_size / 6))
            img = Image.alpha_composite(glow, img)
        if shadow_layer is not None:
            sh = shadow_layer.filter(ImageFilter.GaussianBlur(base_size / 14))
            img = Image.alpha_composite(sh, img)
        if box_layer is not None:
            img = Image.alpha_composite(box_layer, img)
        if alpha < 1.0:
            a = img.getchannel("A").point(lambda v: int(v * alpha))
            img.putalpha(a)
        return img


FRAME = 1 / 30


def build_pages(r: CaptionRenderer, words: list[dict]) -> list[list[dict]]:
    pages = paginate(words, r.tpl.words_per_page)
    out = []
    for p in pages:  # split anything that would need 3+ lines at this font size
        while len(p) > 1 and not r.fit_page(p):
            k = len(p) - 1
            while k > 1 and not r.fit_page(p[:k]):
                k -= 1
            out.append(p[:k])
            p = p[k:]
        out.append(p)
    return out


def build_caption_track(words: list[dict], duration: float, template_id: str, width: int, height: int,
                        position: str, workdir: Path, style: dict | None = None) -> tuple[Path | None, int]:
    """Render caption frames and a concat list. Returns (list_path, band_y) or (None, 0) if no words.

    `words` must already be on the output timeline (seconds from clip start,
    after silence removal).
    """
    words = [w for w in words if not w.get("event") and w["e"] > 0 and w["s"] < duration and w["w"].strip()]
    if not words:
        return None, 0
    words = mark_keywords(words)
    r = CaptionRenderer(template_id, width, height, position, style)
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

    pages = build_pages(r, words)
    for pi, page in enumerate(pages):
        page_start = max(0.0, page[0]["s"])
        next_start = pages[pi + 1][0]["s"] if pi + 1 < len(pages) else duration
        # hold each phrase a little after it's spoken (readability), but never overlap the next
        page_end = min(next_start, page[-1]["e"] + 0.6, duration)
        for wi, w in enumerate(page):
            t0 = max(page_start, w["s"]) if wi else page_start
            t1 = page[wi + 1]["s"] if wi + 1 < len(page) else page_end
            if t1 - t0 < FRAME:
                continue
            if tpl.anim == "pop" and t1 - t0 > 4 * FRAME:
                add(r.render(page, wi, 0.86), t0)
                add(r.render(page, wi, 1.08), t0 + 2 * FRAME)
                add(r.render(page, wi, 1.0), t0 + 4 * FRAME)
            elif tpl.anim == "fade" and wi == 0 and t1 - t0 > 5 * FRAME:
                add(r.render(page, -1, 1.0, 0.35), t0)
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


def caption_pages(words: list[dict], template_id: str, style: dict | None, width: int = 1080,
                  height: int = 1920) -> list[list[dict]]:
    """The exact phrase grouping the export will use (for the editor's live preview)."""
    words = [w for w in words if not w.get("event") and w["w"].strip()]
    if not words:
        return []
    r = CaptionRenderer(template_id, width, height, "lower", style)
    return build_pages(r, mark_keywords(words))


def _escape(p: Path) -> str:
    return str(p).replace("'", "'\\''")


def render_sample(template_id: str, width: int = 1080, height: int = 1920, style: dict | None = None,
                  text: str = "Go viral") -> Image.Image:
    """Static preview image for the template picker / style editor: second word active."""
    r = CaptionRenderer(template_id, width, height, "middle", style)
    toks = text.split()[:6] or ["Go", "viral"]
    page = mark_keywords([{"w": t, "s": i * 0.4, "e": i * 0.4 + 0.3} for i, t in enumerate(toks)])
    return r.render(page, min(1, len(page) - 1))
