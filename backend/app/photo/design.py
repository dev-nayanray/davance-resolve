"""Agent 17's designs: the formats you asked for, cut from your photo, with your text. Nothing is invented.

Each design is the photo (after colour, retouching and compositing) cropped to the format around the faces or the
middle, with your text in a panel inside the safe area. The text colour against its panel must reach 4.5:1 (WCAG
AA), checked the same way as the video cards. In Resolve the same design is a Fusion composition on the photo.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

import numpy as np
from PIL import Image, ImageDraw

from app.graphics import cards
from app.photo import fusion
from app.photo import recipe as rc
from app.photo.choices import FORMATS


def plan_outputs(recipe: Dict[str, Any], shape, faces: Optional[List[Dict[str, float]]], formats: List[str],
                 text: str, comp_dir: str) -> List[Dict[str, Any]]:
    """One output per format: where it is cut from (fractions of the uncropped photo), its text, its composition."""
    outputs = []
    for fmt in formats:
        spec = FORMATS[fmt]
        w, h = spec["size"]
        box = rc.crop_box_for(shape, f"{w}:{h}", faces)
        size = 0.055 if h >= w else 0.07
        out: Dict[str, Any] = {"format": fmt, "label": spec["label"], "size": [w, h], "crop_box": box,
                               "text": text or None, "text_size": size,
                               "contrast": cards.worst_contrast() if text else None}
        if fmt == "product_white" and (recipe.get("composite") or {}).get("background") not in ("white",):
            out["note"] = "a product on white needs the background set to white (Compositing); the photo's own background is used"
        comp_path = os.path.join(comp_dir, f"design_{fmt}.comp")
        layers = (recipe.get("composite") or {}).get("layers") or {}
        out["fusion_comp"] = fusion.write(comp_path, layers if (recipe.get("composite") or {}).get("background") else {},
                                          text={"text": text, "size": size, "center": [0.5, 0.12]} if text else None)
        outputs.append(out)
    return outputs


def _draw_text(image: Image.Image, text: str, size_fraction: float) -> Dict[str, Any]:
    w, h = image.size
    left, top, right, bottom = cards.safe_box(w, h)
    draw = ImageDraw.Draw(image, "RGBA")
    size = max(14, int(h * size_fraction))
    font = cards._fit(draw, text, size, int((right - left) * 0.9))
    tb = draw.textbbox((0, 0), text, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    pad = max(8, th // 2)
    x = (w - tw) // 2
    y = bottom - th - 2 * pad
    draw.rectangle([x - pad, y - pad, x + tw + pad, y + th + pad], fill=cards.PANEL)
    draw.text((x - tb[0], y - tb[1]), text, font=font, fill=cards.TEXT)
    return {"text_box": [x - pad, y - pad, x + tw + pad, y + th + pad], "inside_safe_area":
            x - pad >= left and x + tw + pad <= right and y - pad >= top and y + th + pad <= bottom}


def render_outputs(recipe: Dict[str, Any], full_rgb: np.ndarray, out_dir: str) -> List[Dict[str, Any]]:
    """The local engine's rendering of each design (the export step calls it with the finished, uncropped photo)."""
    from app.photo.engine import save_image

    files = []
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(recipe["file"])[0])
    for out in (recipe.get("design") or {}).get("outputs", []):
        w, h = out["size"]
        cut = rc.apply_crop(full_rgb, out["crop_box"])
        pic = rc.cover(cut, (w, h))
        image = Image.fromarray((np.clip(pic, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB")
        text_info = _draw_text(image, out["text"], out["text_size"]) if out.get("text") else {}
        path = os.path.join(out_dir, "designs", f"{stem}_{out['format']}.jpg")
        info = save_image(np.asarray(image, dtype=np.float32) / 255.0, path, fmt="jpeg", quality=92)
        info.update(photo=recipe["photo"], kind="design", format_name=out["format"], width=w, height=h, **text_info)
        files.append(info)
    return files
