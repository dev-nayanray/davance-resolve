"""Agent 18's checks on the exported files, each with the number it measured and the limit it used.

The exported picture is compared with the preview you approved: colour difference (CIE76 delta E in Lab), sharpness
and noise. Retouching is checked for over-smoothing (how much fine texture is left in the faces), compositing for
an empty or solid matte and for missing layer files, and the export for its format, size, bit depth and colour
profile. The originals' fingerprints are compared with the ones taken at intake.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import cv2
import numpy as np
from PIL import Image

from app.photo import analysis
from app.photo import fusion
from app.photo.recipe import ellipse_mask

DELTA_E_PASS, DELTA_E_CHECK = 3.0, 6.0       # mean CIE76 delta E: under 3 hardly visible; over 6 clearly different
SHARPNESS_RATIO_MIN = 0.75                    # export keeps at least 75 % of the approved preview's sharpness
NOISE_INCREASE_MAX = 1.5                      # noise sigma may rise by at most 1.5 (0-255 units)
TEXTURE_KEPT_MIN = 0.6                        # retouched faces keep at least 60 % of their fine texture
COMPARE_SIDE = 768


def _magic_format(path: str) -> str:
    with open(path, "rb") as fh:
        head = fh.read(12)
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"):
        return "heic"
    return "unknown"


def file_facts(path: str) -> Dict[str, Any]:
    facts: Dict[str, Any] = {"file": os.path.basename(path), "exists": os.path.isfile(path)}
    if not facts["exists"]:
        return facts
    facts.update(bytes=os.path.getsize(path), format=_magic_format(path))
    data = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if data is None:
        facts["decodes"] = False
        return facts
    facts.update(decodes=True, width=int(data.shape[1]), height=int(data.shape[0]),
                 bit_depth=16 if data.dtype == np.uint16 else 8, channels=1 if data.ndim == 2 else int(data.shape[2]))
    try:
        with Image.open(path) as img:
            facts["icc_profile"] = bool(img.info.get("icc_profile"))
            facts["exif"] = len(img.getexif()) > 0
    except Exception:  # noqa: BLE001
        facts["icc_profile"] = None  # Pillow cannot read this file's header (for example 16-bit colour TIFF)
    return facts


def _lab(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb.astype(np.float32), cv2.COLOR_RGB2Lab)


def compare(reference: np.ndarray, result: np.ndarray) -> Dict[str, Any]:
    """Colour difference, sharpness ratio and noise change of `result` against `reference` (same framing).

    Both come in at about the same size (COMPARE_SIDE). Sharpness and noise are measured on each picture as it is:
    resampling one to the other's size, even by a pixel (577 against 578 wide, from rounding), blurs every pixel a
    little and made a good export read about 40 % softer. Only the colour difference needs the same pixel grid.
    """
    same_grid = cv2.resize(result, (reference.shape[1], reference.shape[0]), interpolation=cv2.INTER_AREA)
    delta = np.sqrt(((_lab(reference) - _lab(same_grid)) ** 2).sum(axis=2))
    ref_sharp = analysis.sharpness(reference)["sharpest_part"]
    res_sharp = analysis.sharpness(result)["sharpest_part"]
    return {"delta_e_mean": round(float(delta.mean()), 2), "delta_e_p95": round(float(np.percentile(delta, 95)), 2),
            "sharpness_ratio": round(res_sharp / ref_sharp, 3) if ref_sharp > 0 else None,
            "noise_change": round(analysis.noise_sigma(result) - analysis.noise_sigma(reference), 2)}


def texture_kept(before: np.ndarray, after: np.ndarray, regions: List[Dict[str, float]]) -> Optional[float]:
    """Fine-texture energy left in the face areas after retouching, as a share of before (1.0 = untouched)."""
    if not regions:
        return None
    after = cv2.resize(after, (before.shape[1], before.shape[0]), interpolation=cv2.INTER_AREA)
    mask = np.zeros(before.shape[:2], np.float32)
    for box in regions:
        mask = np.maximum(mask, ellipse_mask(before.shape[:2], box, grow=1.0, feather=0.05))
    if mask.sum() < 50:
        return None

    def energy(rgb: np.ndarray) -> float:
        y = analysis.luma(rgb)
        hf = y - cv2.GaussianBlur(y, (0, 0), 1.5)
        return float(((hf ** 2) * mask).sum() / mask.sum())

    e0 = energy(before)
    return round(energy(after) / e0, 3) if e0 > 0 else None


def matte_check(path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not path:
        return None
    if not os.path.isfile(path):
        return {"ok": False, "why": "the matte file is missing"}
    with Image.open(path) as img:
        alpha = np.asarray(img.getchannel("A") if img.mode == "RGBA" else img.convert("L"), dtype=np.float32) / 255.0
    coverage = float((alpha > 0.5).mean())
    soft_edge = float(((alpha > 0.05) & (alpha < 0.95)).mean())
    ok = 0.05 <= coverage <= 0.95
    return {"ok": ok, "subject_share": round(coverage, 3), "soft_edge_share": round(soft_edge, 4),
            "why": None if ok else ("the matte keeps almost nothing" if coverage < 0.05 else "the matte keeps almost everything")}


def layers_check(comp_path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not comp_path:
        return None
    if not os.path.isfile(comp_path):
        return {"ok": False, "why": "the Fusion composition is missing"}
    with open(comp_path, encoding="utf-8") as fh:
        files = fusion.referenced_files(fh.read())
    missing = [os.path.basename(f) for f in files if not os.path.isfile(f)]
    return {"ok": not missing, "composition": os.path.basename(comp_path), "layer_files": [os.path.basename(f) for f in files],
            "missing": missing, "why": f"missing layer file(s): {', '.join(missing)}" if missing else None}


def verdict(checks: Dict[str, Any]) -> str:
    """pass / check / fail for one photo, from its checks."""
    if not checks.get("file", {}).get("decodes") or checks.get("original_changed"):
        return "fail"
    problems = [k for k, v in checks.items() if isinstance(v, dict) and v.get("ok") is False]
    return "check" if problems else "pass"
