"""On-screen graphics, drawn as full-frame transparent PNGs at the cut's size.

  title        — the film's title over the opening seconds;
  lower third  — a person's name and role the first time their clip is on screen (brief "people");
  location     — a place name and its coordinates at the start of its section (brief "locations");
  end card     — the title and the credits, including every attribution a licence requires.
Text stays inside the title-safe area (5 % margins; for 9:16 also clear of the top 12 % and the
bottom 20 %, where the apps put their buttons). Each card is checked for contrast: the text
colour against its own panel must reach 4.5:1 (WCAG AA).
A real animated map needs a Fusion template the owner supplies; that stays a manual step.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

TEXT = (255, 255, 255, 255)
PANEL = (10, 14, 22, 190)
ACCENT = (245, 196, 66, 255)
FADE = True


def _luminance(rgb: Tuple[int, int, int]) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: Tuple[int, int, int], b: Tuple[int, int, int]) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return round((la + 0.05) / (lb + 0.05), 2)


def panel_on_black(panel=PANEL) -> Tuple[int, int, int]:
    """The panel's colour over the darkest picture (the worst case for a dark panel is a bright one; see below)."""
    alpha = panel[3] / 255
    return tuple(int(c * alpha) for c in panel[:3])  # type: ignore[return-value]


def panel_on_white(panel=PANEL) -> Tuple[int, int, int]:
    alpha = panel[3] / 255
    return tuple(int(c * alpha + 255 * (1 - alpha)) for c in panel[:3])  # type: ignore[return-value]


def worst_contrast() -> float:
    """Text against the panel over a white picture: the lowest contrast the card can have."""
    return contrast(TEXT[:3], panel_on_white())


def safe_box(width: int, height: int) -> Tuple[int, int, int, int]:
    margin_x, margin_y = int(width * 0.05), int(height * 0.05)
    if height > width:
        return margin_x, int(height * 0.12), width - margin_x, int(height * 0.80)
    return margin_x, margin_y, width - margin_x, height - margin_y


def _font(size: int):
    from PIL import ImageFont

    return ImageFont.load_default(size=size)


def _canvas(width: int, height: int):
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    return image, ImageDraw.Draw(image)


def _fit(draw, text: str, size: int, max_width: int):
    font = _font(size)
    while size > 12 and draw.textbbox((0, 0), text, font=font)[2] > max_width:
        size = int(size * 0.9)
        font = _font(size)
    return font


def _save(image, path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image.save(path)
    return path


def title_card(text: str, width: int, height: int, path: str) -> Dict[str, Any]:
    image, draw = _canvas(width, height)
    x0, y0, x1, y1 = safe_box(width, height)
    font = _fit(draw, text, int(min(width, height) * 0.09), x1 - x0 - 80)
    box = draw.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    cx, cy = width // 2, (y0 + y1) // 2
    draw.rectangle([cx - tw // 2 - 40, cy - th // 2 - 30, cx + tw // 2 + 40, cy + th // 2 + 40], fill=PANEL)
    draw.text((cx - tw // 2, cy - th // 2 - box[1]), text, font=font, fill=TEXT)
    draw.rectangle([cx - tw // 4, cy + th // 2 + 22, cx + tw // 4, cy + th // 2 + 28], fill=ACCENT)
    return {"png": _save(image, path), "text": text}


def lower_third(name: str, role: str, width: int, height: int, path: str) -> Dict[str, Any]:
    image, draw = _canvas(width, height)
    x0, y0, x1, y1 = safe_box(width, height)
    big = _fit(draw, name, int(height * (0.045 if width > height else 0.03)), (x1 - x0) // 2)
    small = _fit(draw, role or " ", int(big.size * 0.62), (x1 - x0) // 2)
    nb, rb = draw.textbbox((0, 0), name, font=big), draw.textbbox((0, 0), role or " ", font=small)
    w = max(nb[2], rb[2]) + 60
    h = (nb[3] - nb[1]) + (rb[3] - rb[1] if role else 0) + 70
    top = y1 - h - int(height * 0.06)
    draw.rectangle([x0, top, x0 + w, top + h], fill=PANEL)
    draw.rectangle([x0, top, x0 + 10, top + h], fill=ACCENT)
    draw.text((x0 + 34, top + 20 - nb[1]), name, font=big, fill=TEXT)
    if role:
        draw.text((x0 + 34, top + 30 + (nb[3] - nb[1]) - rb[1]), role, font=small, fill=(220, 226, 235, 255))
    return {"png": _save(image, path), "text": f"{name} — {role}" if role else name}


def location_card(name: str, lat: Optional[float], lon: Optional[float], width: int, height: int, path: str) -> Dict[str, Any]:
    image, draw = _canvas(width, height)
    x0, y0, _, _ = safe_box(width, height)
    coords = ""
    if lat is not None and lon is not None:
        coords = f"{abs(lat):.4f}° {'N' if lat >= 0 else 'S'}   {abs(lon):.4f}° {'E' if lon >= 0 else 'W'}"
    big = _font(int(min(width, height) * 0.045))
    small = _font(int(big.size * 0.6))
    nb = draw.textbbox((0, 0), name, font=big)
    cb = draw.textbbox((0, 0), coords or " ", font=small)
    w, h = max(nb[2], cb[2]) + 90, (nb[3] - nb[1]) + (cb[3] - cb[1]) + 60
    draw.rectangle([x0, y0, x0 + w, y0 + h], fill=PANEL)
    pin = (x0 + 30, y0 + 28)
    draw.ellipse([pin[0] - 10, pin[1] - 10, pin[0] + 10, pin[1] + 10], fill=ACCENT)
    draw.polygon([(pin[0] - 8, pin[1] + 5), (pin[0] + 8, pin[1] + 5), (pin[0], pin[1] + 24)], fill=ACCENT)
    draw.text((x0 + 56, y0 + 16 - nb[1]), name, font=big, fill=TEXT)
    if coords:
        draw.text((x0 + 56, y0 + 26 + (nb[3] - nb[1]) - cb[1]), coords, font=small, fill=(220, 226, 235, 255))
    return {"png": _save(image, path), "text": f"{name} {coords}".strip()}


def end_card(title: str, credits: List[str], width: int, height: int, path: str) -> Dict[str, Any]:
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (width, height), (8, 10, 16, 235))
    draw = ImageDraw.Draw(image)
    x0, y0, x1, y1 = safe_box(width, height)
    big = _fit(draw, title, int(min(width, height) * 0.07), x1 - x0)
    small = _font(int(min(width, height) * 0.03))
    y = y0 + int((y1 - y0) * 0.15)
    tb = draw.textbbox((0, 0), title, font=big)
    draw.text(((width - tb[2]) // 2, y), title, font=big, fill=TEXT)
    y += (tb[3] - tb[1]) + int(height * 0.06)
    shown = []
    for line in credits:
        font = _fit(draw, line, small.size, x1 - x0)
        lb = draw.textbbox((0, 0), line, font=font)
        if y + (lb[3] - lb[1]) > y1:
            break
        draw.text(((width - lb[2]) // 2, y), line, font=font, fill=(220, 226, 235, 255))
        y += int((lb[3] - lb[1]) * 1.7)
        shown.append(line)
    return {"png": _save(image, path), "text": title, "credits": shown, "credits_left_out": credits[len(shown):]}
