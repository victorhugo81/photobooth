"""Photo frame / theme compositing using Pillow.

Each theme function receives the raw captured Image and returns a new Image
(possibly larger due to border padding). An optional `frame_color` tuple
overrides the border colour so it can be matched to the chosen background.
The CSS live preview in index.html mirrors the visual style.
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont


def _get_img_label() -> str:
    try:
        data = json.loads((Path(__file__).parent / "templates" / "data" / "label.json").read_text())
        return data.get("text", "PHOTOBOOTH") or "PHOTOBOOTH"
    except Exception:
        return "PHOTOBOOTH"


_FONT_DIR = Path(__file__).parent / "static" / "fonts"
_DEJAVU   = Path("/usr/share/fonts/truetype/dejavu")


def _load_font(size: int, *candidates: Path) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """First font in *candidates* that loads; Pillow's default as last resort."""
    for path in candidates:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                continue
    return ImageFont.load_default(size=size)


def _label_font(size: int):
    """Script font for the photo label (matches the gallery/live-show headings).
    Drop a file at static/fonts/label.ttf to override."""
    return _load_font(size,
                      _FONT_DIR / "label.ttf",
                      _FONT_DIR / "Pacifico-Regular.ttf",
                      _DEJAVU / "DejaVuSans-Bold.ttf")


def _date_font(size: int):
    """Clean sans-serif for the date line."""
    return _load_font(size,
                      _FONT_DIR / "date.ttf",
                      _FONT_DIR / "Montserrat-SemiBold.ttf",
                      _DEJAVU / "DejaVuSans.ttf")


def _fit_font(draw: ImageDraw.ImageDraw, text: str, loader, size: int, max_w: int):
    """Shrink *size* until *text* fits within *max_w* pixels."""
    font = loader(size)
    while size > 12 and draw.textlength(text, font=font) > max_w:
        size = int(size * 0.92)
        font = loader(size)
    return font


Color = tuple[int, int, int]


def _text_color(bg: Color) -> Color:
    """Return black or white depending on background luminance."""
    lum = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    return (30, 30, 30) if lum > 128 else (225, 225, 225)


# ── Theme implementations ────────────────────────────────────────────────────

def _apply_none(img: Image.Image, frame_color: Color | None = None, label: str | None = None) -> Image.Image:
    return img


def _apply_classic(img: Image.Image, frame_color: Color | None = None, label: str | None = None) -> Image.Image:
    """Polaroid frame — even border on three sides, wider at bottom."""
    color = (255, 255, 255)
    w, h = img.size
    bx = int(w * 0.03)
    bt = int(h * 0.04)
    bb = int(h * 0.20)

    out = Image.new("RGB", (w + bx * 2, h + bt + bb), color)
    out.paste(img, (bx, bt))


    # Two-line caption in the wide bottom border:
    #   label (script font, large)
    #   DATE  (small caps sans, letter-spaced, muted)
    draw = ImageDraw.Draw(out)
    label = (label or "").strip() or _get_img_label()
    date_str = datetime.date.today().strftime("%B %d, %Y").upper()
    max_w = int(out.width * 0.88)

    label_font = _fit_font(draw, label, _label_font, int(bb * 0.36), max_w)
    date_font  = _date_font(max(12, int(bb * 0.11)))
    date_text  = " ".join(date_str)  # simple letter-spacing

    lb = draw.textbbox((0, 0), label, font=label_font)
    db = draw.textbbox((0, 0), date_text, font=date_font)
    label_h, date_h = lb[3] - lb[1], db[3] - db[1]
    gap = int(bb * 0.07)
    block_top = h + bt + (bb - (label_h + gap + date_h)) // 2

    ink   = _text_color(color)
    muted = tuple(int(c * 0.55 + b * 0.45) for c, b in zip(ink, color))

    draw.text(((out.width - (lb[2] - lb[0])) // 2 - lb[0], block_top - lb[1]),
              label, font=label_font, fill=ink)
    draw.text(((out.width - (db[2] - db[0])) // 2 - db[0], block_top + label_h + gap - db[1]),
              date_text, font=date_font, fill=muted)
    return out


def _apply_birthday(img: Image.Image, frame_color: Color | None = None, label: str | None = None) -> Image.Image:
    """Rainbow stripe border. frame_color tints the palette when provided."""
    w, h = img.size
    pad = int(min(w, h) * 0.06)

    base_colors: list[Color] = [
        (255, 107, 107),
        (255, 217,  61),
        (107, 203, 119),
        ( 77, 150, 255),
        (255, 107, 206),
    ]

    if frame_color:
        # Blend each stripe 40 % toward the dominant background colour
        fr, fg, fb = frame_color
        colors = [
            (int(r * 0.6 + fr * 0.4), int(g * 0.6 + fg * 0.4), int(b * 0.6 + fb * 0.4))
            for r, g, b in base_colors
        ]
    else:
        colors = base_colors

    out = Image.new("RGB", (w + pad * 2, h + pad * 2), (255, 255, 255))
    draw = ImageDraw.Draw(out)

    sw = out.width // len(colors) + 1
    for i, c in enumerate(colors):
        x0, x1 = i * sw, (i + 1) * sw
        draw.rectangle([(x0, 0),       (x1, pad)],         fill=c)
        draw.rectangle([(x0, h + pad), (x1, out.height)],  fill=c)

    sh = out.height // len(colors) + 1
    for i, c in enumerate(colors):
        y0, y1 = i * sh, (i + 1) * sh
        draw.rectangle([(0,       y0), (pad,       y1)], fill=c)
        draw.rectangle([(w + pad, y0), (out.width, y1)], fill=c)

    out.paste(img, (pad, pad))
    return out


def _apply_vintage(img: Image.Image, frame_color: Color | None = None, label: str | None = None) -> Image.Image:
    """Sepia + reduced contrast + warm border."""
    gray = img.convert("L")
    sepia = Image.merge("RGB", [
        gray.point(lambda x: min(255, int(x * 1.08))),
        gray.point(lambda x: min(255, int(x * 0.86))),
        gray.point(lambda x: min(255, int(x * 0.67))),
    ])
    sepia = ImageEnhance.Contrast(sepia).enhance(0.85)

    border_color = frame_color or (160, 128, 88)
    w, h = sepia.size
    pad = int(min(w, h) * 0.06)
    out = Image.new("RGB", (w + pad * 2, h + pad * 2), border_color)
    out.paste(sepia, (pad, pad))
    return out


# ── Registry ─────────────────────────────────────────────────────────────────

THEMES: dict[str, dict] = {
    "none":     {"name": "Original",  "apply": _apply_none,     "preview": "#6c757d"},
    "classic":  {"name": "Classic",   "apply": _apply_classic,  "preview": "#ffffff"},
    "birthday": {"name": "Birthday",  "apply": _apply_birthday, "preview": "#ffd93d"},
    "vintage":  {"name": "Vintage",   "apply": _apply_vintage,  "preview": "#c8a876"},
}


def apply_theme(
    img: Image.Image,
    theme_id: str,
    frame_color: Color | None = None,
    label: str | None = None,
) -> Image.Image:
    """*label* is the caption text (per event); falls back to label.json."""
    fn = THEMES.get(theme_id, THEMES["none"])["apply"]
    return fn(img, frame_color=frame_color, label=label)


def theme_list() -> list[dict]:
    return [{"id": k, "name": v["name"], "preview": v["preview"]} for k, v in THEMES.items()]
