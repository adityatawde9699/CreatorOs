"""Render a thumbnail (a video frame plus one text layer) at 1280x720 and check it in code:
word count, contrast of the text against what is behind it, letter height at small display
sizes, subject size, and whether the text covers the face."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

W, H = 1280, 720
FONT = Path(__file__).parent / "fonts" / "Anton-Regular.ttf"
MAX_WORDS = 4  # the plan's brief: at most four words
SMALLEST_WIDTH = 168  # YouTube's smallest common thumbnail (suggested-video sidebar)
MIN_LETTER_PX = 7  # letters shorter than this at SMALLEST_WIDTH are hard to read
MIN_CONTRAST = 4.5  # WCAG AA for normal text
MIN_FACE_SHARE = 0.12  # a face narrower than this share of the frame reads as small
PAD = 56
Position = Literal["left", "right", "top", "bottom", "center"]


class Design(BaseModel):
    text: str = Field(default="", max_length=60)
    position: Position = "left"
    size: int = Field(default=150, ge=48, le=260)  # px at 1280x720
    color: str = Field(default="#FFFFFF", pattern=r"^#[0-9A-Fa-f]{6}$")
    outline: bool = True
    band: bool = False  # a dark band behind the text
    zoom: float = Field(default=1.0, ge=1.0, le=1.8)
    focus_x: float = Field(default=0.5, ge=0, le=1)  # where the zoom centres
    focus_y: float = Field(default=0.5, ge=0, le=1)


@dataclass
class Check:
    id: str
    ok: bool
    detail: str


@dataclass
class Rendered:
    image: Image.Image
    text_box: tuple[int, int, int, int] | None
    checks: list[Check] = field(default_factory=list)


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def luminance(rgb: tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def crop_window(size: tuple[int, int], d: Design) -> tuple[float, float, float, float]:
    """(left, top, width, height) of the source frame that fills the 16:9 canvas: a centred
    16:9 crop of a wider or taller frame, then zoomed around the focus point."""
    fw, fh = float(size[0]), float(size[1])
    target = W / H
    cw, ch = (fh * target, fh) if fw / fh > target else (fw, fw / target)
    cw, ch = cw / d.zoom, ch / d.zoom
    cx = min(max(d.focus_x * fw, cw / 2), fw - cw / 2)
    cy = min(max(d.focus_y * fh, ch / 2), fh - ch / 2)
    return cx - cw / 2, cy - ch / 2, cw, ch


def frame_to_canvas(frame: Image.Image, d: Design) -> Image.Image:
    img = frame.convert("RGB")
    left, top, cw, ch = crop_window(img.size, d)
    box = (round(left), round(top), round(left + cw), round(top + ch))
    return img.crop(box).resize((W, H), Image.Resampling.LANCZOS)


def _lines(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for w in words:
        trial = f"{line} {w}".strip()
        if line and font.getlength(trial) > max_width:
            lines.append(line)
            line = w
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


def render(
    frame: Image.Image, d: Design, face_box: tuple[float, float, float, float] | None
) -> Rendered:
    """face_box: (x, y, w, h) as shares of the source frame, for the subject checks."""
    canvas = frame_to_canvas(frame, d)
    draw = ImageDraw.Draw(canvas)
    text = " ".join(d.text.split())
    out = Rendered(canvas, None)
    if text:
        font = ImageFont.truetype(str(FONT), d.size)
        width_share = 0.55 if d.position in ("left", "right") else 0.9
        lines = _lines(text, font, int(W * width_share))
        ascent, descent = font.getmetrics()
        line_h = int((ascent + descent) * 0.98)
        block_w = int(max(font.getlength(line) for line in lines))
        block_h = line_h * len(lines)
        x = {"left": PAD, "right": W - PAD - block_w}.get(d.position, (W - block_w) // 2)
        y = {"top": PAD, "bottom": H - PAD - block_h}.get(d.position, (H - block_h) // 2)
        box = (x, y, x + block_w, y + block_h)
        behind = canvas.crop(box).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
        if d.band:
            band = Image.new("RGBA", (block_w + 48, block_h + 32), (10, 10, 10, 200))
            canvas.paste(band, (x - 24, y - 16), band)
            behind = canvas.crop(box).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
        fill = _rgb(d.color)
        stroke = max(4, d.size // 16) if d.outline else 0
        stroke_fill = (0, 0, 0) if luminance(fill) > 0.4 else (255, 255, 255)
        for i, line in enumerate(lines):
            draw.text(
                (x, y + i * line_h),
                line,
                font=font,
                fill=fill,
                stroke_width=stroke,
                stroke_fill=stroke_fill,
            )
        out.text_box = box
        out.checks += _text_checks(text, fill, behind, stroke, stroke_fill, font)  # type: ignore[arg-type]
    out.checks += _subject_checks(d, face_box, out.text_box, frame.size)
    return out


def _text_checks(
    text: str,
    fill: tuple[int, int, int],
    behind: tuple[int, int, int],
    stroke: int,
    stroke_fill: tuple[int, int, int],
    font: ImageFont.FreeTypeFont,
) -> list[Check]:
    words = len(text.split())
    out = [Check("words", words <= MAX_WORDS, f"{words} words (aim for {MAX_WORDS} or fewer)")]
    against_picture = contrast(fill, behind)
    against_outline = contrast(fill, stroke_fill) if stroke else 0.0
    c = max(against_picture, against_outline)
    where = "its outline" if against_outline > against_picture else "the picture behind it"
    out.append(
        Check(
            "contrast",
            c >= MIN_CONTRAST,
            f"{c:.1f}:1 against {where} (WCAG AA asks {MIN_CONTRAST}:1)",
        )
    )
    cap = font.getbbox("H")[3] - font.getbbox("H")[1]
    small = cap * SMALLEST_WIDTH / W
    out.append(
        Check(
            "legibility",
            small >= MIN_LETTER_PX,
            f"letters {small:.1f} px tall at {SMALLEST_WIDTH} px wide (aim for {MIN_LETTER_PX}+)",
        )
    )
    return out


def _subject_checks(
    d: Design,
    face: tuple[float, float, float, float] | None,
    text_box: tuple[int, int, int, int] | None,
    frame_size: tuple[int, int],
) -> list[Check]:
    if face is None:
        return [
            Check(
                "subject", True, "no face found in this frame; fine if the subject isn't a person"
            )
        ]
    fx, fy, fw, fh = face
    sw, sh = frame_size
    left, top, cw, _ = crop_window(frame_size, d)
    scale = W / cw
    x0, y0 = (fx * sw - left) * scale, (fy * sh - top) * scale
    x1, y1 = x0 + fw * sw * scale, y0 + fh * sh * scale
    share = (x1 - x0) / W
    out = [
        Check(
            "subject",
            share >= MIN_FACE_SHARE,
            f"the face is {share:.0%} of the width (aim for {MIN_FACE_SHARE:.0%}+)",
        )
    ]
    visible = x1 > 0 and x0 < W and y1 > 0 and y0 < H
    if not visible:
        out.append(Check("face_visible", False, "the zoom crops the face out"))
    elif text_box:
        tx0, ty0, tx1, ty1 = text_box
        ix = max(0.0, min(x1, tx1) - max(x0, tx0))
        iy = max(0.0, min(y1, ty1) - max(y0, ty0))
        covered = ix * iy / max(1.0, (x1 - x0) * (y1 - y0))
        out.append(Check("face_clear", covered < 0.15, f"text covers {covered:.0%} of the face"))
    return out
