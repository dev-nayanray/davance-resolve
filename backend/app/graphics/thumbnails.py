"""Thumbnails from real frames of the verified main render (graded, as the viewer will see it).

Frames are taken across the film, away from cuts and from on-screen graphics, and scored on
measures of the frame itself (OpenCV):
  sharpness   — variance of the Laplacian;
  exposure    — how close the mean brightness is to a well-exposed middle;
  colour      — Hasler and Süsstrunk's colourfulness;
  face        — a frontal face found (OpenCV's Haar cascade, no download), where this OpenCV still
                has it (OpenCV 5 moved it out; then the other three share its weight).
The best three that differ from each other (perceptual hash and at least 3 s apart) become
1280x720 thumbnails. The text goes in the calmer half (top or bottom), clear of the corner
where YouTube shows the length, and gets a panel when the picture behind it would leave it
under 4.5:1 contrast. Each file is kept under 2 MB, YouTube's limit.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

WIDTH, HEIGHT = 1280, 720
MAX_BYTES = 2 * 1024 * 1024
CANDIDATES = 40
CUT_MARGIN = 0.6
MIN_APART_SECONDS = 3.0
MIN_HASH_DISTANCE = 12
WEIGHTS = {"sharpness": 0.4, "exposure": 0.25, "colour": 0.2, "face": 0.15}


def candidate_times(duration: float, avoid: List[Tuple[float, float]], cuts: List[float]) -> List[float]:
    if duration <= 2:
        return [duration / 2] if duration > 0 else []
    step = max(0.5, (duration - 2) / CANDIDATES)
    times, t = [], 1.0
    while t < duration - 1.0:
        if not any(s - 0.2 <= t <= e + 0.2 for s, e in avoid) and not any(abs(t - c) < CUT_MARGIN for c in cuts):
            times.append(round(t, 2))
        t += step
    return times


def _frame(video: str, seconds: float, out: str) -> bool:
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{seconds:.3f}", "-i", video, "-frames:v", "1",
           "-vf", f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT}", out]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=120)
    except (subprocess.SubprocessError, OSError):
        return False
    return os.path.isfile(out)


def measure(path: str) -> Dict[str, float]:
    import cv2

    image = cv2.imread(path)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    mean = float(gray.mean()) / 255.0
    b, g, r = (image[..., i].astype(np.float64) for i in range(3))
    rg, yb = r - g, 0.5 * (r + g) - b
    colour = float(np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2))
    return {"sharpness": round(sharp, 1), "brightness": round(mean, 3), "exposure": round(max(0.0, 1 - abs(mean - 0.45) * 2), 3),
            "colour": round(colour, 1), "faces": _faces(gray)}


def _faces(gray: np.ndarray) -> Optional[int]:
    """Frontal faces found, or None where this OpenCV has no Haar cascade (OpenCV 5 moved it out)."""
    import cv2

    if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
        return None
    cascade = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"))
    if cascade.empty():
        return None
    return int(len(cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=6, minSize=(60, 60))))


def score(rows: List[Dict[str, Any]]) -> None:
    top_sharp = max((r["measures"]["sharpness"] for r in rows), default=1.0) or 1.0
    top_colour = max((r["measures"]["colour"] for r in rows), default=1.0) or 1.0
    for r in rows:
        m = r["measures"]
        parts = {"sharpness": np.log1p(m["sharpness"]) / np.log1p(top_sharp), "exposure": m["exposure"],
                 "colour": m["colour"] / top_colour}
        weights = {k: WEIGHTS[k] for k in parts}
        if m["faces"] is not None:  # without a face detector the other measures share its weight
            parts["face"], weights["face"] = (1.0 if m["faces"] else 0.0), WEIGHTS["face"]
        r["score"] = round(float(sum(weights[k] * v for k, v in parts.items()) / sum(weights.values())), 3)


def pick(rows: List[Dict[str, Any]], count: int = 3) -> List[Dict[str, Any]]:
    import imagehash
    from PIL import Image

    chosen: List[Dict[str, Any]] = []
    for row in sorted(rows, key=lambda r: (-r["score"], r["seconds"])):
        row["hash"] = imagehash.phash(Image.open(row["path"]))
        if all(abs(row["seconds"] - c["seconds"]) >= MIN_APART_SECONDS and row["hash"] - c["hash"] >= MIN_HASH_DISTANCE
               for c in chosen):
            chosen.append(row)
        if len(chosen) == count:
            break
    # Too few different frames: take the next best anyway, and say so.
    for row in sorted(rows, key=lambda r: (-r["score"], r["seconds"])):
        if len(chosen) == count:
            break
        if row not in chosen:
            row["similar"] = True
            chosen.append(row)
    return chosen


def _detail(gray: np.ndarray) -> float:
    import cv2

    return float((cv2.Canny(gray, 80, 160) > 0).mean())


def compose(frame_path: str, text: str, out_path: str) -> Dict[str, Any]:
    import cv2
    from PIL import Image, ImageDraw, ImageFont

    from app.graphics.cards import contrast

    image = Image.open(frame_path).convert("RGB")
    gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
    top_detail, bottom_detail = _detail(gray[: HEIGHT // 2]), _detail(gray[HEIGHT // 2:])
    band = "top" if top_detail <= bottom_detail else "bottom"
    draw = ImageDraw.Draw(image)
    size = 96
    font = ImageFont.load_default(size=size)
    max_width = int(WIDTH * 0.75)  # clear of the length badge in the bottom-right corner
    while size > 40 and draw.textbbox((0, 0), text, font=font)[2] > max_width:
        size -= 6
        font = ImageFont.load_default(size=size)
    box = draw.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    x = int(WIDTH * 0.05)
    y = int(HEIGHT * 0.08) if band == "top" else int(HEIGHT * 0.80) - th
    region = np.array(image)[max(0, y - 10): y + th + 10, x: x + tw]
    behind = tuple(int(v) for v in region.reshape(-1, 3).mean(axis=0)) if region.size else (0, 0, 0)
    text_colour = (255, 255, 255)
    ratio = contrast(text_colour, behind)
    panel = ratio < 4.5
    if panel:
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        ImageDraw.Draw(overlay).rectangle([x - 24, y - 18 + box[1], x + tw + 24, y + th + 24 + box[1]], fill=(8, 10, 16, 200))
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(image)
        alpha = 200 / 255
        behind_after = tuple(int(c * alpha + b * (1 - alpha)) for c, b in zip((8, 10, 16), behind))
        ratio_after = contrast(text_colour, behind_after)
    else:
        ratio_after = ratio
    draw.text((x, y), text, font=font, fill=text_colour, stroke_width=max(3, size // 16), stroke_fill=(0, 0, 0))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    quality = 92
    while True:
        image.save(out_path, "JPEG", quality=quality, optimize=True)
        if os.path.getsize(out_path) <= MAX_BYTES or quality <= 50:
            break
        quality -= 8
    return {"text_band": band, "contrast_behind_text": ratio, "panel_added": panel, "contrast_with_panel": round(ratio_after, 2),
            "size_bytes": os.path.getsize(out_path), "jpeg_quality": quality}


def from_render(video: str, duration: float, texts: List[str], out_dir: str, slug: str,
                avoid: List[Tuple[float, float]], cuts: List[float]) -> Dict[str, Any]:
    times = candidate_times(duration, avoid, cuts)
    rows: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="davance_thumb_") as tmp:
        for n, t in enumerate(times):
            path = os.path.join(tmp, f"f{n:03d}.png")
            if _frame(video, t, path):
                rows.append({"seconds": t, "path": path, "measures": measure(path)})
        if not rows:
            return {"thumbnails": [], "error": "no frame could be read from the render"}
        score(rows)
        chosen = pick(rows)
        thumbs = []
        for i, row in enumerate(chosen):
            text = texts[i % len(texts)]
            out = os.path.join(out_dir, f"{slug}_frame_v{i + 1}.jpg")
            checks = compose(row["path"], text, out)
            thumbs.append({"variation_id": f"v{i + 1}", "file_path": out, "text": text, "source_seconds": row["seconds"],
                           "score": row["score"], "measures": row["measures"], "checks": checks,
                           "similar_to_another": bool(row.get("similar"))})
    return {"thumbnails": thumbs, "candidates": len(rows), "weights": WEIGHTS, "source_video": video}


def avoid_windows(fusion_plan: Optional[Dict[str, Any]]) -> List[Tuple[float, float]]:
    graphics = ((fusion_plan or {}).get("graphics") or {}).get("main") or []
    return [(float(g["start"]), float(g["end"])) for g in graphics if isinstance(g, dict) and "start" in g]
