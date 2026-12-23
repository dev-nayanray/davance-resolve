"""Colour correction and look, as numbers Resolve can take, checked on the frames themselves.

Agent 5, technical correction, per clip and grouped by camera:
  - white balance by grey world: the mid-tone pixels of a scene average to grey, so each channel gets the slope
    that makes its mid-tone mean equal to the others (limited, so a scene that really is warm is not turned blue);
  - exposure: one slope for all channels that brings the mean brightness to the target, limited, and lowered when
    it would push more highlights into clipping;
  - log footage: the conversion LUT the camera metadata names (Phase 6), on node 1 with the correction;
  - matching: every camera is brought to the brightness of the camera that carries the A-roll, so the cut
    between angles does not jump.
  The correction is checked by applying it to the sampled frames, as Resolve would (slope, offset, power,
  saturation), and measuring again: the check passes only if the measured result is within the tolerances.

Agent 6, look and node plan: node 1 the technical correction, node 2 the look as a CDL, node 3 a creative LUT.
Resolve's scripting API cannot add nodes, so a node the clip does not have is a manual step for the owner, never
merged silently into node 1.

Limits stated plainly: a few frames per clip are measured, not every frame; grey world is wrong for a scene that
is mostly one colour (a forest, a sunset), so a correction near the limit is flagged for the owner to look at; a
log clip is measured before its conversion LUT.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.media import color as color_engine

SAMPLE_POINTS = (0.25, 0.5, 0.75)
TARGET_LUMA = 0.45  # mean brightness, 0..1: a little under middle, as most graded footage sits
EXPOSURE_TOLERANCE = 0.04  # closer than this to the target: no exposure change
EXPOSURE_LIMITS = (0.70, 1.45)
WB_LIMITS = (0.80, 1.25)
WB_TOLERANCE = 0.02  # a channel within 2 % of grey is left alone
MID_TONES = (0.15, 0.85)
CLIP_LEVEL = 0.98
QC = {"balance": 0.05, "luma": 0.06, "clipping_increase": 0.01, "camera_match": 0.05}

LOOKS: Dict[str, Dict[str, Any]] = {
    "natural": {"title": "Natural", "slope": (1.0, 1.0, 1.0), "offset": (0.0, 0.0, 0.0), "power": (1.0, 1.0, 1.0),
                "saturation": 1.0, "about": "the corrected picture, nothing added"},
    "warm_documentary": {"title": "Warm documentary", "slope": (1.04, 1.0, 0.95), "offset": (0.0, 0.0, 0.0),
                         "power": (1.0, 1.0, 1.0), "saturation": 1.05,
                         "about": "slightly warm, a little more colour: the usual travel and documentary look"},
    "cool": {"title": "Cool", "slope": (0.96, 1.0, 1.04), "offset": (0.0, 0.0, 0.0), "power": (1.0, 1.0, 1.0),
             "saturation": 0.95, "about": "slightly cool and calm"},
    "high_contrast": {"title": "High contrast", "slope": (1.05, 1.05, 1.05), "offset": (-0.02, -0.02, -0.02),
                      "power": (1.08, 1.08, 1.08), "saturation": 1.1, "about": "deeper shadows, brighter highlights"},
}
DEFAULT_LOOK = "natural"


def rgb_frames(path: str, duration: float) -> List[np.ndarray]:
    """A few frames of the clip as RGB floats 0..1."""
    frames = []
    for point in SAMPLE_POINTS:
        at = max(0.0, min(duration - 0.1, duration * point)) if duration > 0.3 else 0.0
        bgr = color_engine.sample_frame(path, at)
        if bgr is not None and bgr.size:
            frames.append(bgr[:, :, ::-1].astype(np.float32) / 255.0)
    return frames


def _luma(rgb: np.ndarray) -> np.ndarray:
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]  # Rec.709


def measure(frames: List[np.ndarray]) -> Optional[Dict[str, float]]:
    if not frames:
        return None
    pixels = np.concatenate([f.reshape(-1, 3) for f in frames])
    luma = _luma(pixels)
    level = pixels.mean(axis=1)  # the channel average, not luma: luma leans on green and would bias the balance
    mid = pixels[(level > MID_TONES[0]) & (level < MID_TONES[1])]
    if len(mid) < 0.05 * len(pixels):
        mid = pixels  # almost no mid-tones (night, snow): use everything
    means = mid.mean(axis=0)
    green = float(means[1]) or 1e-6
    return {
        "luma": round(float(luma.mean()), 4),
        "r_g": round(float(means[0]) / green, 4),
        "b_g": round(float(means[2]) / green, 4),
        "clipped": round(float((pixels >= CLIP_LEVEL).mean()), 4),  # share of channel values at the top: a saturated colour is not a clipped pixel
        "crushed": round(float((luma <= 0.02).mean()), 4),
        "balance": round(max(abs(float(means[0]) / green - 1), abs(float(means[2]) / green - 1)), 4),
    }


def apply_cdl(rgb: np.ndarray, cdl: Dict[str, Any]) -> np.ndarray:
    """ASC CDL as Resolve applies it: out = clamp(in * slope + offset) ** power, then saturation (Rec.709 luma)."""
    slope, offset, power = (np.asarray(cdl[k], dtype=np.float32) for k in ("slope", "offset", "power"))
    out = np.clip(rgb * slope + offset, 0.0, 1.0) ** power
    luma = _luma(out)[..., None]
    return np.clip(luma + float(cdl["saturation"]) * (out - luma), 0.0, 1.0)


def _clamp(value: float, limits: Tuple[float, float]) -> float:
    return min(limits[1], max(limits[0], value))


@dataclass
class Correction:
    cdl: Dict[str, Any]
    reasons: List[str]
    at_limit: List[str]


def correction(before: Dict[str, float], frames: List[np.ndarray], target_luma: float = TARGET_LUMA) -> Correction:
    reasons, at_limit = [], []
    # White balance: scale red and blue to green's mid-tone level.
    wb = [1.0, 1.0, 1.0]
    for index, key, name in ((0, "r_g", "red"), (2, "b_g", "blue")):
        ratio = before[key]
        if abs(ratio - 1) > WB_TOLERANCE and ratio > 0:
            wanted = 1.0 / ratio
            wb[index] = _clamp(wanted, WB_LIMITS)
            reasons.append(f"{name} {'lowered' if wanted < 1 else 'raised'} {abs(wb[index] - 1) * 100:.0f} % "
                           f"(mid-tones were {ratio:.2f}× green)")
            if wb[index] != wanted:
                at_limit.append(f"{name} balance needed {wanted:.2f}, limited to {wb[index]:.2f}: maybe the scene "
                                "really is that colour; look at it")
    # Do not clip highlights to remove a cast: ease the balance back towards none until at most 1 % more clip.
    full = list(wb)
    for step in range(10, -1, -1):
        trial = [1 + (w - 1) * step / 10 for w in full]
        test = [apply_cdl(f, {"slope": trial, "offset": (0, 0, 0), "power": (1, 1, 1), "saturation": 1.0}) for f in frames]
        if not frames or measure(test)["clipped"] <= before["clipped"] + QC["clipping_increase"]:
            break
    if trial != full:
        at_limit.append(f"white balance eased to {step * 10} % of what grey world asked, to keep highlights from clipping")
    wb = [round(w, 4) for w in trial]
    balanced = [apply_cdl(f, {"slope": wb, "offset": (0, 0, 0), "power": (1, 1, 1), "saturation": 1.0}) for f in frames]
    luma = measure(balanced)["luma"] if balanced else before["luma"]
    gain = 1.0
    if abs(luma - target_luma) > EXPOSURE_TOLERANCE and luma > 0:
        wanted = target_luma / luma
        gain = _clamp(wanted, EXPOSURE_LIMITS)
        if gain > 1:  # do not throw away highlights to brighten: at most 1 % more clipped pixels
            while gain > 1.0:
                trial = [apply_cdl(f, {"slope": [w * gain for w in wb], "offset": (0, 0, 0), "power": (1, 1, 1),
                                       "saturation": 1.0}) for f in frames]
                if measure(trial)["clipped"] <= before["clipped"] + QC["clipping_increase"]:
                    break
                gain = round(gain - 0.02, 3)
            gain = max(gain, 1.0)
        reasons.append(f"exposure {'up' if gain > 1 else 'down'} {abs(gain - 1) * 100:.0f} % "
                       f"(mean brightness {luma:.2f}, target {target_luma:.2f})")
        if abs(gain - wanted) > 0.02:
            at_limit.append(f"exposure needed ×{wanted:.2f}, used ×{gain:.2f} (limit or highlight protection)")
    slope = [round(w * gain, 4) for w in wb]
    if not reasons:
        reasons.append("balanced and exposed already: no change")
    return Correction({"slope": slope, "offset": [0.0, 0.0, 0.0], "power": [1.0, 1.0, 1.0], "saturation": 1.0},
                      reasons, at_limit)


def _off_grey(balance: float) -> str:
    """The cast as a person reads it. With (almost) no green in the picture the ratio is meaningless, so say so."""
    if balance >= 10:
        return "far off grey: one colour fills the picture (almost no green to compare with)"
    return f"{balance * 100:.0f} % off grey"


def check(before: Dict[str, float], frames: List[np.ndarray], cdl: Dict[str, Any], target_luma: float) -> Dict[str, Any]:
    """Apply the correction to the frames and measure again."""
    after = measure([apply_cdl(f, cdl) for f in frames])
    problems = []
    if after["balance"] > QC["balance"] and after["balance"] >= before["balance"] - 0.005:
        problems.append(f"colour cast left: {_off_grey(after['balance'])}")
    elif after["balance"] > QC["balance"]:
        problems.append(f"colour cast reduced but not gone: {_off_grey(after['balance'])} (limited correction)")
    if abs(after["luma"] - target_luma) > QC["luma"]:
        problems.append(f"brightness {after['luma']:.2f} is not near the target {target_luma:.2f}")
    if after["clipped"] > before["clipped"] + QC["clipping_increase"]:
        problems.append(f"clipped pixels rose from {before['clipped'] * 100:.1f} % to {after['clipped'] * 100:.1f} %")
    return {"before": before, "after": after, "passed": not problems, "problems": problems, "tolerances": QC,
            "method": "the CDL applied to the sampled frames in numpy, as Resolve applies it; measured again"}


def look_cdl(look: str) -> Dict[str, Any]:
    spec = LOOKS[look]
    return {"slope": list(spec["slope"]), "offset": list(spec["offset"]), "power": list(spec["power"]),
            "saturation": spec["saturation"]}


def build_grade(clips: List[Dict[str, Any]], *, look: str = DEFAULT_LOOK, look_lut: Optional[str] = None,
                reference_camera: Optional[str] = None) -> Dict[str, Any]:
    """clips: {source_file_id, file, camera, frames, log_lut}. Returns the grade: cameras, clips with nodes, QC."""
    look = look if look in LOOKS else DEFAULT_LOOK
    measured = []
    for clip in clips:
        before = measure(clip["frames"])
        if before is None:
            measured.append({**clip, "before": None})
            continue
        measured.append({**clip, "before": before})
    # Cameras: the reference is the A-roll camera; every camera is brought to the same brightness.
    cameras: Dict[str, List[Dict[str, Any]]] = {}
    for clip in measured:
        cameras.setdefault(clip.get("camera") or "unknown camera", []).append(clip)
    reference = reference_camera if reference_camera in cameras else (next(iter(cameras)) if cameras else None)
    rows, camera_rows = [], []
    for clip in measured:
        name = clip.get("camera") or "unknown camera"
        nodes: List[Dict[str, Any]] = []
        row: Dict[str, Any] = {"source_file_id": clip["source_file_id"], "file": clip["file"], "camera": name,
                               "frames_measured": len(clip["frames"]), "log_lut": clip.get("log_lut")}
        if clip["before"] is None:
            row.update(nodes=[], qc={"passed": False, "problems": ["no frame could be read"]}, reasons=[], at_limit=[])
            rows.append(row)
            continue
        fix = correction(clip["before"], clip["frames"])
        node1: Dict[str, Any] = {"index": 1, "name": "Technical correction", "cdl": fix.cdl}
        if clip.get("log_lut"):
            node1["lut"] = clip["log_lut"]
            fix.reasons.append(f"log footage: conversion LUT {clip['log_lut']} on this node (measured before it)")
        nodes.append(node1)
        if look != "natural":
            nodes.append({"index": 2, "name": f"Look: {LOOKS[look]['title']}", "cdl": look_cdl(look)})
        if look_lut:
            nodes.append({"index": 3, "name": f"Creative LUT: {look_lut}", "lut": look_lut})
        row.update(nodes=nodes, reasons=fix.reasons, at_limit=fix.at_limit,
                   qc=check(clip["before"], clip["frames"], fix.cdl, TARGET_LUMA))
        rows.append(row)
    for name, members in cameras.items():
        done = [r for r in rows if r["camera"] == name and r.get("qc", {}).get("after")]
        afters = [r["qc"]["after"]["luma"] for r in done]
        befores = [r["qc"]["before"]["luma"] for r in done]
        camera_rows.append({"camera": name, "clips": len(members), "reference": name == reference,
                            "luma_before": round(median(befores), 4) if befores else None,
                            "luma_after": round(median(afters), 4) if afters else None})
    ref_luma = next((c["luma_after"] for c in camera_rows if c["reference"]), None)
    for row in camera_rows:
        if ref_luma is not None and row["luma_after"] is not None:
            row["difference_to_reference"] = round(abs(row["luma_after"] - ref_luma), 4)
            row["matched"] = row["difference_to_reference"] <= QC["camera_match"]
    return {
        "look": look,
        "look_title": LOOKS[look]["title"],
        "look_about": LOOKS[look]["about"],
        "look_lut": look_lut,
        "reference_camera": reference,
        "cameras": camera_rows,
        "clips": rows,
        "target_luma": TARGET_LUMA,
        "node_plan": [
            {"index": 1, "name": "Technical correction", "what": "white balance and exposure (CDL), log conversion LUT"},
            {"index": 2, "name": "Look", "what": f"{LOOKS[look]['title']} (CDL)" if look != "natural" else "not used"},
            {"index": 3, "name": "Creative LUT", "what": look_lut or "not used"},
        ],
        "limits": [
            f"{len(SAMPLE_POINTS)} frames measured per clip, not every frame",
            "grey world is wrong for a scene that is mostly one colour: a correction at its limit is flagged",
            "Resolve's scripting cannot add nodes: a node a clip does not have becomes a manual step",
        ],
    }
