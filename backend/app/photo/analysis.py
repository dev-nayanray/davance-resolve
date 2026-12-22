"""Agent 13's measurements: metadata from the file, and what the pixels show. Nothing is guessed.

Every number says how it was measured. A RAW file cannot be decoded on this machine (Resolve develops it), so its
pixels are measured on the preview Resolve makes; until then its measurements are "not measured" with the reason.
"""
from __future__ import annotations

import hashlib
import math
import os
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import ExifTags, Image, ImageOps

RAW_EXTENSIONS = {".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".raf", ".orf", ".rw2", ".dng",
                  ".pef", ".srw", ".3fr", ".iiq", ".x3f", ".erf", ".kdc", ".mrw", ".rwl"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif", ".webp", ".bmp"}
PHOTO_EXTENSIONS = RAW_EXTENSIONS | IMAGE_EXTENSIONS
ANALYSIS_SIZE = 1024  # long side, in pixels, of the copy that is measured
NOISE_CROP = 1024     # side of the full-resolution middle part the noise is measured on
SHARPNESS_CONTRAST = 0.7  # contrast every picture is stretched to before its sharpness is measured

# Thresholds, with why.
SOFT_SHARPNESS = 40.0      # Laplacian variance of the sharpest part below this: soft (checked on test images)
BLURRED_SHARPNESS = 12.0   # below this: blurred
CLIPPED_LIMIT = 2.0        # % of pixels at 250 or more: highlights lost
CRUSHED_LIMIT = 5.0        # % of pixels at 5 or less: shadows lost
CAST_LIMIT = 0.10          # 10 % difference between a channel and green in the mid-tones: a visible colour cast
ENCODING_GAMMA = 2.2       # pixel values are light to the 1/2.2 (as recipe.GAMMA)
EXPOSURE_BAND = (0.28, 0.72)  # median luma inside this band: exposure is left alone (bright and dark scenes are fine)
NOISY_SIGMA = 6.0          # noise sigma (0-255) above this: visible noise
DUPLICATE_DISTANCE = 6     # dHash bits that may differ for two photos to count as the same picture


def is_raw(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in RAW_EXTENSIONS


def is_photo(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in PHOTO_EXTENSIONS


def sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ─── Metadata ───────────────────────────────────────────────────────────────


def _number(value: Any) -> Optional[float]:
    try:
        if isinstance(value, tuple) and len(value) == 2:
            return float(Fraction(int(value[0]), int(value[1]))) if value[1] else None
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _gps_degrees(values: Any, ref: Any) -> Optional[float]:
    try:
        d, m, s = (_number(v) for v in values)
        result = d + m / 60 + s / 3600
        return round(-result if str(ref).upper() in {"S", "W"} else result, 6)
    except (TypeError, ValueError):
        return None


def read_metadata(path: str) -> Dict[str, Any]:
    """Camera, lens, settings, date, place and colour profile, as written in the file. Missing stays missing."""
    meta: Dict[str, Any] = {"file": os.path.basename(path), "bytes": os.path.getsize(path),
                            "format": os.path.splitext(path)[1].lower().lstrip("."), "raw": is_raw(path),
                            "read_by": "Pillow (EXIF)"}
    if is_raw(path):
        meta["note"] = "RAW: camera data is read by Resolve when it develops the file"
        return meta
    try:
        with Image.open(path) as img:
            meta.update(width=img.width, height=img.height, mode=img.mode,
                        icc_profile=bool(img.info.get("icc_profile")))
            exif = img.getexif()
            tags = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
            sub = {ExifTags.TAGS.get(k, k): v for k, v in exif.get_ifd(0x8769).items()}
            gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in exif.get_ifd(0x8825).items()}
    except Exception as exc:  # noqa: BLE001
        meta["error"] = f"cannot read: {exc}"
        return meta
    meta["camera"] = " ".join(str(tags.get(k, "")).strip("\x00 ") for k in ("Make", "Model")).strip() or None
    meta["lens"] = (str(sub.get("LensModel", "")).strip("\x00 ") or None)
    meta["iso"] = _number(sub.get("ISOSpeedRatings") or sub.get("PhotographicSensitivity"))
    exposure = _number(sub.get("ExposureTime"))
    meta["shutter"] = (f"1/{round(1 / exposure)}" if exposure and exposure < 1 else f"{exposure:g}s") if exposure else None
    meta["aperture"] = _number(sub.get("FNumber"))
    meta["focal_length"] = _number(sub.get("FocalLength"))
    meta["taken"] = str(sub.get("DateTimeOriginal") or tags.get("DateTime") or "") or None
    meta["orientation"] = int(tags["Orientation"]) if str(tags.get("Orientation", "")).isdigit() else None
    if gps.get("GPSLatitude") and gps.get("GPSLongitude"):
        meta["gps"] = {"lat": _gps_degrees(gps["GPSLatitude"], gps.get("GPSLatitudeRef")),
                       "lon": _gps_degrees(gps["GPSLongitude"], gps.get("GPSLongitudeRef"))}
    return meta


# ─── Pixels ─────────────────────────────────────────────────────────────────


def load_rgb(path: str, long_side: Optional[int] = ANALYSIS_SIZE) -> np.ndarray:
    """The picture upright (EXIF orientation applied), as float RGB 0..1, scaled so its long side is `long_side`."""
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode in {"I;16", "I;16B", "I"}:
            arr = np.asarray(img, dtype=np.float32) / 65535.0
            arr = np.repeat(arr[..., None], 3, axis=2)
        else:
            arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    if arr.dtype != np.float32:
        arr = arr.astype(np.float32)
    if long_side and max(arr.shape[:2]) > long_side:
        scale = long_side / max(arr.shape[:2])
        arr = cv2.resize(arr, (max(1, round(arr.shape[1] * scale)), max(1, round(arr.shape[0] * scale))),
                         interpolation=cv2.INTER_AREA)
    return arr


def luma(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


def sharpness(rgb: np.ndarray) -> Dict[str, float]:
    """Laplacian variance (0-255 scale) of the whole picture and of its sharpest part (90th percentile of 8x8 tiles).

    The sharpest part is what matters: a portrait with a soft background is sharp where the subject is.
    The picture is first stretched to a standard contrast (1st to 99th percentile over 0.7 of the range), so a dark
    or flat photo is not called soft for being dark: the Laplacian grows with contrast, not only with detail.
    """
    y = luma(rgb)
    p1, p99 = np.percentile(y, (1, 99))
    gray = ((y - p1) * (SHARPNESS_CONTRAST / max(float(p99 - p1), 0.05)) * 255).astype(np.float32)
    lap = cv2.Laplacian(gray, cv2.CV_32F)
    h, w = gray.shape
    tiles = [float(lap[y:y + h // 8, x:x + w // 8].var()) for y in range(0, h - h // 8 + 1, max(1, h // 8))
             for x in range(0, w - w // 8 + 1, max(1, w // 8))]
    return {"whole": round(float(lap.var()), 1), "sharpest_part": round(float(np.percentile(tiles, 90)), 1)}


def exposure(rgb: np.ndarray) -> Dict[str, float]:
    y = luma(rgb)
    y8 = (y * 255).round()
    median = float(np.median(y))
    return {
        "mean": round(float(y.mean()), 3), "median": round(median, 3),
        "p1": round(float(np.percentile(y, 1)), 3), "p99": round(float(np.percentile(y, 99)), 3),
        "clipped_highlights_pct": round(float((y8 >= 250).mean() * 100), 2),
        "crushed_shadows_pct": round(float((y8 <= 5).mean() * 100), 2),
        # Only a picture whose median is outside EXPOSURE_BAND is changed, and only to the edge of the band: a bright
        # beach or a night street is meant to look so. Limited to +-2 stops.
        "suggested_stops": _band_stops(median),
    }


def _band_stops(median: float) -> float:
    """Stops of light that bring the (encoded) median to the band's edge; encoded values are light to the 1/2.2."""
    low, high = EXPOSURE_BAND
    target = low if median < low else high if median > high else median
    return round(max(-2.0, min(2.0, ENCODING_GAMMA * math.log2(max(target, 1e-3) / max(median, 1e-3)))), 2)


def white_balance(rgb: np.ndarray) -> Dict[str, Any]:
    """Grey-world on the mid-tones: the average colour of everything neither dark nor bright should be neutral.

    A sunset or a coloured wall fills a picture with one colour on purpose, so the gains are limited and the result
    is a suggestion that Agent 15 applies only partly.
    """
    y = luma(rgb)
    # Mid-tones relative to the picture's own range, so a dark photo is judged on the same parts as a bright one;
    # nearly black and clipped pixels never count.
    low, high = np.percentile(y, (15, 85))
    mask = (y >= low) & (y <= high) & (y > 0.02) & (rgb.max(axis=2) < 0.98)
    if mask.sum() < 100:
        mask = np.ones_like(y, dtype=bool)
    mean = rgb[mask].mean(axis=0)
    r, g, b = (float(v) for v in mean)
    g = max(g, 1e-4)
    cast_r, cast_b = r / g - 1, b / g - 1
    if max(abs(cast_r), abs(cast_b)) < CAST_LIMIT:
        cast = "neutral"
    elif cast_r - cast_b > 0:
        cast = "warm" if cast_r > 0 else "green-yellow"
    else:
        cast = "cool" if cast_b > 0 else "green"
    gains = [max(0.8, min(1.25, g / max(r, 1e-4))), 1.0, max(0.8, min(1.25, g / max(b, 1e-4)))]
    return {"mean_rgb": [round(r, 3), round(g, 3), round(b, 3)], "cast": cast,
            "cast_red_pct": round(cast_r * 100, 1), "cast_blue_pct": round(cast_b * 100, 1),
            "neutral_gains": [round(v, 3) for v in gains], "measured_by": "grey-world on the mid-tones"}


def noise_crop(path: str, side: int = NOISE_CROP) -> np.ndarray:
    """The middle of the picture at full resolution: scaling a photo down averages its noise away."""
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        w, h = img.size
        cw, ch = min(side, w), min(side, h)
        box = ((w - cw) // 2, (h - ch) // 2, (w - cw) // 2 + cw, (h - ch) // 2 + ch)
        return np.asarray(img.convert("RGB").crop(box), dtype=np.float32) / 255.0


def noise_sigma(rgb: np.ndarray) -> float:
    """Immerkaer's fast noise estimate on the luma, in 0-255 units (give it full-resolution pixels: noise_crop)."""
    gray = (luma(rgb) * 255).astype(np.float32)
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)
    conv = cv2.filter2D(gray, -1, kernel)[1:-1, 1:-1]
    h, w = gray.shape
    return round(float(math.sqrt(math.pi / 2) * np.abs(conv).sum() / (6 * (w - 2) * (h - 2))), 2)


FACE_MODEL_ENV = "PHOTO_FACE_MODEL"  # path to OpenCV's YuNet face model (face_detection_yunet_*.onnx), if installed
_FACE_DETECTOR: Any = None


def face_model_path() -> Optional[str]:
    path = os.environ.get(FACE_MODEL_ENV, "")
    return path if path and os.path.isfile(path) else None


def faces(rgb: np.ndarray) -> Optional[List[Dict[str, float]]]:
    """Faces found by OpenCV's YuNet detector, as boxes in fractions of the picture (x, y, w, h).

    None means "not measured": the detector needs its model file, which is not installed unless you agree to it.
    """
    global _FACE_DETECTOR
    model = face_model_path()
    if model is None:
        return None
    h, w = rgb.shape[:2]
    if _FACE_DETECTOR is None:
        _FACE_DETECTOR = cv2.FaceDetectorYN.create(model, "", (w, h), 0.8, 0.3, 50)
    _FACE_DETECTOR.setInputSize((w, h))
    bgr = cv2.cvtColor((rgb * 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    _, found = _FACE_DETECTOR.detect(bgr)
    boxes = []
    for row in (found if found is not None else []):
        x, y, fw, fh = (float(v) for v in row[:4])
        if fw >= min(h, w) * 0.04:
            boxes.append({"x": round(max(0.0, x) / w, 4), "y": round(max(0.0, y) / h, 4), "w": round(fw / w, 4),
                          "h": round(fh / h, 4), "score": round(float(row[-1]), 3)})
    return boxes


def dhash(rgb: np.ndarray) -> str:
    small = cv2.resize((luma(rgb) * 255).astype(np.uint8), (9, 8), interpolation=cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def hash_distance(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def measure(rgb: np.ndarray, full_res: Optional[np.ndarray] = None) -> Dict[str, Any]:
    """Everything Agent 13 measures on one picture. `full_res`: a full-resolution part for the noise (noise_crop)."""
    return {"size_measured": [int(rgb.shape[1]), int(rgb.shape[0])], "sharpness": sharpness(rgb),
            "exposure": exposure(rgb), "white_balance": white_balance(rgb),
            "noise_sigma": noise_sigma(full_res if full_res is not None else rgb),
            "noise_measured_on": "the middle of the photo at full resolution" if full_res is not None else "the copy",
            "faces": faces(rgb), "dhash": dhash(rgb), "measured_by": "OpenCV and numpy on a copy, long side 1024"}


def measure_file(path: str) -> Dict[str, Any]:
    return measure(load_rgb(path), noise_crop(path))


def findings(m: Dict[str, Any]) -> Tuple[str, List[str], List[str]]:
    """(keep / check / reject, what is wrong, what it needs) from the measurements."""
    problems: List[str] = []
    needs: List[str] = []
    sharp = m["sharpness"]["sharpest_part"]
    if sharp < BLURRED_SHARPNESS:
        problems.append(f"blurred (sharpest part {sharp} < {BLURRED_SHARPNESS})")
    elif sharp < SOFT_SHARPNESS:
        problems.append(f"soft (sharpest part {sharp} < {SOFT_SHARPNESS})")
    exp = m["exposure"]
    if exp["clipped_highlights_pct"] > CLIPPED_LIMIT:
        problems.append(f"highlights lost on {exp['clipped_highlights_pct']} % of the picture")
    if exp["crushed_shadows_pct"] > CRUSHED_LIMIT:
        problems.append(f"shadows lost on {exp['crushed_shadows_pct']} % of the picture")
    if abs(exp["suggested_stops"]) >= 0.3:
        needs.append(f"exposure {exp['suggested_stops']:+.2f} stops")
    if m["white_balance"]["cast"] != "neutral":
        needs.append(f"white balance (a {m['white_balance']['cast']} cast)")
    if m["noise_sigma"] > NOISY_SIGMA:
        problems.append(f"noisy (sigma {m['noise_sigma']} > {NOISY_SIGMA})")
        needs.append("noise reduction")
    if m["faces"] is None:
        pass  # not measured: no face model; a photo you mark as a portrait is still retouched
    elif m["faces"]:
        needs.append(f"portrait retouching ({len(m['faces'])} face(s))")
    if sharp < BLURRED_SHARPNESS:
        return "reject", problems, needs
    return ("check" if problems else "keep"), problems, needs
