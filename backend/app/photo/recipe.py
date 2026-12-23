"""The edit recipe: one description of everything done to a photo, and its rendering by the local engine.

The recipe is what the agents write and what you approve. The Resolve engine turns it into Resolve calls (SetCDL,
SetProperties, a version, Fusion compositions, effects); the local engine applies the same numbers to the pixels
with numpy and OpenCV, so tests and machines without Resolve see a real result. Where the local engine can only
approximate Resolve (its look presets, its Face Refinement), the recipe says so.

Colour follows the ASC CDL: out = clamp(in * slope + offset) ** power, then saturation around Rec. 709 luma. The
local engine applies it to the picture's encoded (display) values, as Resolve does for a photo in a Rec. 709 gamma
timeline.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

GAMMA = 2.2  # stops and white-balance gains are measured on light; the CDL works on encoded values

# Resolve's look presets (PhotoAlbumItemProperties.SourceLookType), and the local engine's approximation of each.
LOOKS: Dict[str, Dict[str, Any]] = {
    "natural": {"resolve": "PHOTO_LOOK_NATURAL", "slope": [1, 1, 1], "power": [1, 1, 1], "offset": [0, 0, 0], "sat": 1.0},
    "warm": {"resolve": "PHOTO_LOOK_WARM", "slope": [1.04, 1.0, 0.95], "power": [1, 1, 1], "offset": [0, 0, 0], "sat": 1.02},
    "cool": {"resolve": "PHOTO_LOOK_COOL", "slope": [0.96, 1.0, 1.05], "power": [1, 1, 1], "offset": [0, 0, 0], "sat": 1.0},
    "vibrant": {"resolve": "PHOTO_LOOK_VIBRANT", "slope": [1, 1, 1], "power": [1, 1, 1], "offset": [0, 0, 0], "sat": 1.2},
    "rich_contrast": {"resolve": "PHOTO_LOOK_RICH_CONTRAST", "slope": [1.06, 1.06, 1.06], "power": [1.12, 1.12, 1.12],
                      "offset": [-0.02, -0.02, -0.02], "sat": 1.08},
    "bright": {"resolve": "PHOTO_LOOK_BRIGHT", "slope": [1, 1, 1], "power": [0.9, 0.9, 0.9], "offset": [0.02, 0.02, 0.02], "sat": 1.0},
    "dramatic": {"resolve": "PHOTO_LOOK_DRAMATIC", "slope": [1.05, 1.05, 1.05], "power": [1.25, 1.25, 1.25],
                 "offset": [-0.03, -0.03, -0.03], "sat": 0.9},
    "gold": {"resolve": "PHOTO_LOOK_GOLD", "slope": [1.06, 1.02, 0.9], "power": [1, 1, 1], "offset": [0, 0, 0], "sat": 1.05},
    "rose": {"resolve": "PHOTO_LOOK_ROSE", "slope": [1.04, 0.97, 1.02], "power": [1, 1, 1], "offset": [0, 0, 0], "sat": 1.0},
    "black_and_white": {"resolve": "PHOTO_LOOK_BW", "slope": [1, 1, 1], "power": [1, 1, 1], "offset": [0, 0, 0], "sat": 0.0},
}
LOCAL_LOOK_NOTE = "the local engine approximates Resolve's look; Resolve applies its own"

# Crop ratios Resolve offers as presets (PhotoAlbumItemProperties.CropRatio); others use a custom crop box.
RESOLVE_CROP_RATIOS = {"16:9": "PHOTO_CROP_RATIO_16X9", "1:1": "PHOTO_CROP_RATIO_1X1", "4:5": "PHOTO_CROP_RATIO_4X5",
                       "2:3": "PHOTO_CROP_RATIO_2X3", "4:3": "PHOTO_CROP_RATIO_4X3"}


def identity_cdl() -> Dict[str, Any]:
    return {"slope": [1.0, 1.0, 1.0], "offset": [0.0, 0.0, 0.0], "power": [1.0, 1.0, 1.0], "saturation": 1.0}


def new_recipe(photo: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "photo": photo["sha256"], "file": photo["file"], "source_path": photo["path"], "raw": bool(photo.get("raw")),
        "color": {"cdl": identity_cdl(), "look": "natural", "reasons": []},
        "transform": {"rotation": 0.0, "crop_ratio": None, "crop_box": None},
        "retouch": {"enabled": False, "regions": [], "strength": 0.0, "manual_steps": [], "reasons": []},
        "composite": {"background": None, "background_file": None, "background_colour": None, "remove_boxes": [],
                      "layers": {}, "fusion_comp": None, "manual_steps": [], "reasons": []},
        "design": {"outputs": []},
        "made_by": [],
    }


def with_stage(recipe: Dict[str, Any], agent: str) -> Dict[str, Any]:
    out = copy.deepcopy(recipe)
    if agent not in out["made_by"]:
        out["made_by"].append(agent)
    return out


def stops_to_slope(stops: float) -> float:
    return round(2 ** (stops / GAMMA), 4)


def gains_to_slope(gains: List[float], amount: float) -> List[float]:
    """Grey-world gains applied only `amount` of the way (in stops), as CDL slopes.

    The grey-world measures the encoded pixel values the CDL works on, so its gains are slopes as they are.
    """
    return [round(float(g) ** amount, 4) for g in gains]


def combine_cdl(cdl: Dict[str, Any], slope: List[float] | None = None, offset: List[float] | None = None,
                power: List[float] | None = None, saturation: float | None = None) -> Dict[str, Any]:
    out = copy.deepcopy(cdl)
    if slope:
        out["slope"] = [round(a * b, 4) for a, b in zip(out["slope"], slope)]
    if offset:
        out["offset"] = [round(a + b, 4) for a, b in zip(out["offset"], offset)]
    if power:
        out["power"] = [round(a * b, 4) for a, b in zip(out["power"], power)]
    if saturation is not None:
        out["saturation"] = round(out["saturation"] * saturation, 4)
    return out


def cdl_strings(cdl: Dict[str, Any]) -> Dict[str, str]:
    """The CDL as Resolve's SetCDL wants it: space-separated strings."""
    join = lambda values: " ".join(f"{v:.4f}" for v in values)  # noqa: E731
    return {"Slope": join(cdl["slope"]), "Offset": join(cdl["offset"]), "Power": join(cdl["power"]),
            "Saturation": f"{cdl['saturation']:.4f}"}


# ─── Local rendering ────────────────────────────────────────────────────────


LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)


def apply_cdl(rgb: np.ndarray, cdl: Dict[str, Any]) -> np.ndarray:
    """Slope, offset, power, then saturation around luma. Works in place on one new array (Phase 12: a 24 MP photo
    needed about four full-size temporary copies); the arithmetic and its order are unchanged, so is the result."""
    slope = np.array(cdl["slope"], np.float32)
    offset = np.array(cdl["offset"], np.float32)
    power = np.array(cdl["power"], np.float32)
    out = rgb * slope
    out += offset
    np.clip(out, 0.0, 1.0, out=out)
    np.power(out, power, out=out)
    y = out[..., 0] * LUMA[0]
    y += out[..., 1] * LUMA[1]
    y += out[..., 2] * LUMA[2]
    y = y[..., None]
    out -= y
    out *= np.float32(cdl["saturation"])
    out += y
    np.clip(out, 0.0, 1.0, out=out)
    return out


def look_cdl(name: str) -> Dict[str, Any]:
    look = LOOKS.get(name) or LOOKS["natural"]
    return {"slope": list(look["slope"]), "offset": list(look["offset"]), "power": list(look["power"]),
            "saturation": look["sat"]}


def ellipse_mask(shape: Tuple[int, int], box: Dict[str, float], grow: float = 1.6, feather: float = 0.15) -> np.ndarray:
    """A soft ellipse over a face box (fractions), grown to take in the forehead, cheeks and neck."""
    h, w = shape
    cx, cy = (box["x"] + box["w"] / 2) * w, (box["y"] + box["h"] / 2) * h
    ax, ay = box["w"] * w * grow / 2, box["h"] * h * grow / 2
    # A column and a row that broadcast: full-size integer grids would take ~190 MB for a 12-megapixel photo.
    yy = np.arange(h, dtype=np.float32)[:, None]
    xx = np.arange(w, dtype=np.float32)[None, :]
    d = ((xx - cx) / max(ax, 1)) ** 2 + ((yy - cy) / max(ay, 1)) ** 2
    return np.clip((1.0 - d) / max(feather, 1e-3), 0.0, 1.0).astype(np.float32)


def smooth_skin(rgb: np.ndarray, regions: List[Dict[str, float]], strength: float) -> np.ndarray:
    """Natural retouching: an edge-preserving smoothing inside the face areas, with half the fine texture put back.

    Only tones are evened out; pores and hair keep their detail (Agent 18 measures how much texture is left).
    """
    if not regions or strength <= 0:
        return rgb
    img8 = (rgb * 255).astype(np.uint8)
    smooth = cv2.bilateralFilter(img8, d=9, sigmaColor=30, sigmaSpace=7).astype(np.float32) / 255.0
    detail = rgb - cv2.GaussianBlur(rgb, (0, 0), 1.2)
    retouched = np.clip(smooth + 0.5 * detail, 0, 1)
    mask = np.zeros(rgb.shape[:2], np.float32)
    for box in regions:
        mask = np.maximum(mask, ellipse_mask(rgb.shape[:2], box))
    mask = (mask * float(strength))[..., None]
    return rgb * (1 - mask) + retouched * mask


def remove_objects(rgb: np.ndarray, boxes: List[Dict[str, float]]) -> np.ndarray:
    """Fills the boxes you marked from their surroundings (OpenCV's Telea inpainting)."""
    if not boxes:
        return rgb
    h, w = rgb.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    for b in boxes:
        x0, y0 = int(b["x"] * w), int(b["y"] * h)
        x1, y1 = int((b["x"] + b["w"]) * w), int((b["y"] + b["h"]) * h)
        mask[max(0, y0):min(h, y1), max(0, x0):min(w, x1)] = 255
    img8 = cv2.cvtColor((rgb * 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    out = cv2.inpaint(img8, mask, max(3, int(min(h, w) * 0.004)), cv2.INPAINT_TELEA)
    return cv2.cvtColor(out, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0


def subject_mask(rgb: np.ndarray, faces: Optional[List[Dict[str, float]]] = None) -> np.ndarray:
    """The subject, separated from the background with OpenCV's GrabCut, as a soft matte 0..1.

    GrabCut starts from a box: the faces grown to a body when faces are known, otherwise the middle 80 %. It is a
    classical method, not Resolve's Magic Mask; a difficult edge (hair against a busy background) needs a person.
    """
    h, w = rgb.shape[:2]
    scale = min(1.0, 800 / max(h, w))
    small = cv2.resize((rgb * 255).astype(np.uint8), (max(1, int(w * scale)), max(1, int(h * scale))),
                       interpolation=cv2.INTER_AREA)
    sh, sw = small.shape[:2]
    if faces:
        x0 = min(f["x"] for f in faces) - 0.6 * max(f["w"] for f in faces)
        x1 = max(f["x"] + f["w"] for f in faces) + 0.6 * max(f["w"] for f in faces)
        y0 = min(f["y"] for f in faces) - 0.3 * max(f["h"] for f in faces)
        rect = (int(max(0.02, x0) * sw), int(max(0.02, y0) * sh), int((min(0.98, x1) - max(0.02, x0)) * sw),
                int((0.98 - max(0.02, y0)) * sh))
    else:
        rect = (int(0.1 * sw), int(0.1 * sh), int(0.8 * sw), int(0.8 * sh))
    mask = np.zeros((sh, sw), np.uint8)
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), mask, rect, bgd, fgd, 5, cv2.GC_INIT_WITH_RECT)
    matte = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 1.0, 0.0).astype(np.float32)
    matte = cv2.GaussianBlur(matte, (0, 0), 1.5)
    return np.clip(cv2.resize(matte, (w, h), interpolation=cv2.INTER_LINEAR), 0, 1)


def cover(image: np.ndarray, size: Tuple[int, int]) -> np.ndarray:
    """Scale and centre-crop `image` to fill (width, height)."""
    w, h = size
    ih, iw = image.shape[:2]
    scale = max(w / iw, h / ih)
    resized = cv2.resize(image, (max(w, round(iw * scale)), max(h, round(ih * scale))), interpolation=cv2.INTER_AREA)
    y0, x0 = (resized.shape[0] - h) // 2, (resized.shape[1] - w) // 2
    return resized[y0:y0 + h, x0:x0 + w]


def crop_box_for(shape: Tuple[int, int], ratio: str, faces: Optional[List[Dict[str, float]]] = None) -> List[float]:
    """The largest box of `ratio` ("4:5") in the picture, centred on the faces when known, else on the middle."""
    h, w = shape
    a, b = (float(x) for x in ratio.split(":"))
    target = a / b
    if w / h > target:
        cw, ch = h * target, float(h)
    else:
        cw, ch = float(w), w / target
    if faces:
        cx = sum((f["x"] + f["w"] / 2) for f in faces) / len(faces) * w
        cy = sum((f["y"] + f["h"] / 2) for f in faces) / len(faces) * h
        cy -= ch * 0.1  # faces a little above the middle
    else:
        cx, cy = w / 2, h / 2
    x0 = min(max(0.0, cx - cw / 2), w - cw)
    y0 = min(max(0.0, cy - ch / 2), h - ch)
    return [round(x0 / w, 4), round(y0 / h, 4), round((x0 + cw) / w, 4), round((y0 + ch) / h, 4)]


def apply_crop(rgb: np.ndarray, box: Optional[List[float]]) -> np.ndarray:
    if not box:
        return rgb
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = int(box[0] * w), int(box[1] * h), int(math.ceil(box[2] * w)), int(math.ceil(box[3] * h))
    return rgb[y0:y1, x0:x1]


def render(rgb: np.ndarray, recipe: Dict[str, Any], *, matte: Optional[np.ndarray] = None,
           background: Optional[np.ndarray] = None) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """The photo as the recipe describes it: colour, retouching, compositing, then the crop. Returns (rgb, alpha)."""
    out = apply_cdl(rgb, recipe["color"]["cdl"])
    if recipe["color"].get("look") and recipe["color"]["look"] != "natural":
        out = apply_cdl(out, look_cdl(recipe["color"]["look"]))
    retouch = recipe.get("retouch") or {}
    if retouch.get("enabled"):
        out = smooth_skin(out, retouch.get("regions") or [], float(retouch.get("strength") or 0))
    comp = recipe.get("composite") or {}
    if comp.get("remove_boxes"):
        out = remove_objects(out, comp["remove_boxes"])
    alpha = None
    if comp.get("background") and matte is not None:
        if comp["background"] == "remove":
            alpha = matte
        else:
            if background is None:
                colour = comp.get("background_colour") or [1.0, 1.0, 1.0]
                background = np.ones_like(out) * np.array(colour, np.float32)
            else:
                background = cover(background, (out.shape[1], out.shape[0]))
            out = out * matte[..., None] + background * (1 - matte[..., None])
    box = (recipe.get("transform") or {}).get("crop_box")
    out = apply_crop(out, box)
    if alpha is not None:
        alpha = apply_crop(alpha, box)
    return out, alpha
