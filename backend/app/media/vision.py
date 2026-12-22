"""Measured shot quality for Agent 3: focus, exposure, black frames, shake, motion and near-duplicates.

Everything here is measured from frames sampled across the clip with OpenCV, never guessed. Each clip is read
at a few points; at each point three consecutive frames are taken, so motion (how much the picture changes)
and shake (how unevenly it moves) can be told apart: a smooth pan moves the same amount every frame, a shaky
hand does not.

The thresholds are starting values from common practice and the test clips. They are exposed in `THRESHOLDS`
and reported with every verdict, so they can be tuned against the owner's own labelled shots.
"""
from __future__ import annotations

import math
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

ANALYSIS_WIDTH = 480  # frames are scaled to this width, so the measures do not depend on the camera's resolution
METHOD = "opencv"
VERSION = "1"

THRESHOLDS: Dict[str, float] = {
    "black_luma": 16.0,           # mean brightness (0-255) below which a frame counts as black…
    "black_peak": 40.0,           # …if even its brightest 1 % stays below this
    "black_share_reject": 0.8,    # a clip whose frames are this black is rejected
    "low_detail_std": 4.0,        # a frame this flat (e.g. clear sky, a wall) gives no focus reading
    "blur_reject": 25.0,          # median sharpness below this: blurred, rejected
    "blur_check": 60.0,           # below this: soft, check
    "clipped_high_check": 0.15,   # share of pixels at 250+ (blown highlights)
    "crushed_low_check": 0.30,    # share of pixels at 5 or below (crushed shadows), when the frame is not black
    "dark_mean_check": 60.0,      # mean brightness below this: under-exposed
    "bright_mean_check": 190.0,   # mean brightness above this: over-exposed
    "camera_move_confidence": 0.75,  # phase-correlation confidence above which the whole picture moved (camera)
    "shake_check": 1.5,           # median frame-to-frame jitter, pixels at analysis width
    "shake_reject": 6.0,
    "short_check": 1.0,           # seconds
    "near_duplicate_bits": 10,    # perceptual-hash distance (of 64) that counts as the same picture
    "near_duplicate_share": 0.6,  # share of one clip's frames found in the other
}


class VisionError(Exception):
    pass


def _gray(frame: np.ndarray) -> np.ndarray:
    import cv2

    if frame.ndim == 3:
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    height, width = frame.shape[:2]
    if width != ANALYSIS_WIDTH:
        new_height = max(2, int(round(height * ANALYSIS_WIDTH / width)))
        frame = cv2.resize(frame, (ANALYSIS_WIDTH, new_height), interpolation=cv2.INTER_AREA)
    return frame


def sample_times(duration: float, wanted: Optional[int] = None) -> List[float]:
    """Evenly spread sample points, away from the very start and end."""
    if duration <= 0:
        return [0.0]
    n = wanted or int(min(12, max(4, duration // 2)))
    return [round(duration * (i + 0.5) / n, 3) for i in range(n)]


def read_samples(path: str, duration: float, wanted: Optional[int] = None) -> List[Tuple[float, List[np.ndarray]]]:
    """Up to three consecutive grey frames at each sample point."""
    import cv2

    capture = cv2.VideoCapture(path)
    if not capture.isOpened():
        raise VisionError("OpenCV cannot open the file")
    samples: List[Tuple[float, List[np.ndarray]]] = []
    try:
        for at in sample_times(duration, wanted):
            capture.set(cv2.CAP_PROP_POS_MSEC, at * 1000.0)
            frames = []
            for _ in range(3):
                ok, frame = capture.read()
                if not ok or frame is None:
                    break
                frames.append(_gray(frame))
            if frames:
                samples.append((at, frames))
    finally:
        capture.release()
    if not samples:
        raise VisionError("no frame could be decoded")
    return samples


def frame_measures(frame: np.ndarray) -> Dict[str, Any]:
    import cv2

    pixels = frame.size
    mean = float(frame.mean())
    peak = float(np.percentile(frame, 99))
    std = float(frame.std())
    black = mean < THRESHOLDS["black_luma"] and peak < THRESHOLDS["black_peak"]
    flat = std < THRESHOLDS["low_detail_std"]
    sharpness = None
    if not (black or flat):
        # Stretch the contrast first (1st to 99th percentile to 0-255), so a dark or low-contrast but sharp
        # picture is not read as soft.
        low = float(np.percentile(frame, 1))
        span = max(peak - low, 1.0)
        stretched = np.clip((frame.astype(np.float64) - low) * (255.0 / span), 0, 255)
        sharpness = float(cv2.Laplacian(stretched, cv2.CV_64F).var())
    return {
        "mean": mean,
        "clipped_high": float((frame >= 250).sum()) / pixels,
        "crushed_low": float((frame <= 5).sum()) / pixels,
        "black": black,
        "flat": flat,
        "sharpness": sharpness,
    }


def _shift(a: np.ndarray, b: np.ndarray) -> Tuple[float, float, float]:
    """How far the whole picture moved between two frames, and how sure (0..1) the reading is.

    A low confidence means only part of the picture moved (a subject, a passing car), not the camera.
    """
    import cv2

    window = cv2.createHanningWindow(a.shape[::-1], cv2.CV_64F)
    (dx, dy), response = cv2.phaseCorrelate(a.astype(np.float64), b.astype(np.float64), window)
    return float(dx), float(dy), float(response)


def phash_of(frame: np.ndarray) -> Optional[int]:
    """64-bit perceptual hash (DCT of a 32×32 thumbnail), as an int; None for a black or flat frame."""
    import cv2

    small = cv2.resize(frame, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float64)
    if small.std() < 2.0:
        return None
    low = cv2.dct(small)[:8, :8]
    bits = (low > np.median(low)).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def analyse_clip(path: str, duration: float, wanted: Optional[int] = None) -> Dict[str, Any]:
    """All measures of one clip, plus the sampled frame hashes used for near-duplicates."""
    samples = read_samples(path, duration, wanted)
    measures = [frame_measures(frames[0]) for _, frames in samples]
    motion: List[float] = []
    jitter: List[float] = []
    for _, frames in samples:
        if len(frames) >= 2 and not frame_measures(frames[0])["black"]:
            motion.append(float(np.abs(frames[1].astype(np.int16) - frames[0].astype(np.int16)).mean()) / 255.0)
        if len(frames) == 3:
            d1, d2 = _shift(frames[0], frames[1]), _shift(frames[1], frames[2])
            if min(d1[2], d2[2]) >= THRESHOLDS["camera_move_confidence"]:
                jitter.append(math.hypot(d2[0] - d1[0], d2[1] - d1[1]))
            else:
                jitter.append(0.0)  # the camera did not move as a whole; only part of the picture changed
    sharp = [m["sharpness"] for m in measures if m["sharpness"] is not None]
    lit = [m for m in measures if not m["black"]]
    return {
        "samples": len(samples),
        "sample_times": [at for at, _ in samples],
        "black_share": round(sum(m["black"] for m in measures) / len(measures), 3),
        "flat_share": round(sum(m["flat"] and not m["black"] for m in measures) / len(measures), 3),
        "sharpness": round(median(sharp), 1) if sharp else None,
        "brightness": round(median(m["mean"] for m in lit), 1) if lit else round(median(m["mean"] for m in measures), 1),
        "clipped_high": round(median(m["clipped_high"] for m in lit), 3) if lit else 0.0,
        "crushed_low": round(median(m["crushed_low"] for m in lit), 3) if lit else 1.0,
        "motion": round(median(motion), 4) if motion else None,
        "shake": round(median(jitter), 2) if jitter else None,
        "hashes": [h for h in (phash_of(frames[0]) for _, frames in samples) if h is not None],
    }


def _distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def near_duplicate_share(a: List[int], b: List[int]) -> float:
    """Share of clip a's sampled pictures that also appear in clip b."""
    if not a or not b:
        return 0.0
    limit = THRESHOLDS["near_duplicate_bits"]
    return sum(any(_distance(x, y) <= limit for y in b) for x in a) / len(a)


def verdict(measured: Dict[str, Any], duration: float) -> Dict[str, Any]:
    """Keep / check / reject, a 0..1 score and the reasons, all from the measures."""
    t = THRESHOLDS
    reasons: List[str] = []
    reject = False
    check = False
    if measured["black_share"] >= t["black_share_reject"]:
        reasons.append(f"black or nearly black ({measured['black_share']:.0%} of sampled frames)")
        reject = True
    sharp = measured.get("sharpness")
    if sharp is None and not reject:
        reasons.append("too little detail to judge focus (a plain surface, or heavy blur)")
        check = True
    elif sharp is not None and sharp < t["blur_reject"]:
        reasons.append(f"blurred (sharpness {sharp:.0f}, below {t['blur_reject']:.0f})")
        reject = True
    elif sharp is not None and sharp < t["blur_check"]:
        reasons.append(f"soft focus (sharpness {sharp:.0f}, below {t['blur_check']:.0f})")
        check = True
    if not reject:
        if measured["clipped_high"] > t["clipped_high_check"]:
            reasons.append(f"blown highlights ({measured['clipped_high']:.0%} of the picture)")
            check = True
        elif measured["brightness"] > t["bright_mean_check"]:
            reasons.append(f"over-exposed (brightness {measured['brightness']:.0f} of 255)")
            check = True
        if measured["crushed_low"] > t["crushed_low_check"]:
            reasons.append(f"crushed shadows ({measured['crushed_low']:.0%} of the picture)")
            check = True
        elif measured["brightness"] < t["dark_mean_check"]:
            reasons.append(f"under-exposed (brightness {measured['brightness']:.0f} of 255)")
            check = True
    shake = measured.get("shake")
    if shake is not None and shake >= t["shake_reject"] and not reject:
        reasons.append(f"very shaky (jitter {shake:.1f} px)")
        reject = True
    elif shake is not None and shake >= t["shake_check"] and not reject:
        reasons.append(f"shaky (jitter {shake:.1f} px)")
        check = True
    if duration < t["short_check"]:
        reasons.append(f"very short ({duration:.1f} s)")
        check = True

    # Score: each part 0..1 from the same measures; reproducible, never a judgement of content.
    focus_part = 0.0 if sharp is None else min(1.0, sharp / (t["blur_check"] * 3))
    exposure_part = max(0.0, 1.0 - abs(measured["brightness"] - 120.0) / 120.0) * (1.0 - min(1.0, measured["clipped_high"] * 3))
    stability_part = 1.0 if shake is None else max(0.0, 1.0 - shake / t["shake_reject"])
    score = 0.0 if measured["black_share"] >= t["black_share_reject"] else round(0.5 * focus_part + 0.3 * exposure_part + 0.2 * stability_part, 3)
    if reject:
        score = min(score, 0.2)
    return {
        "verdict": "reject" if reject else ("check" if check else "keep"),
        "score": score,
        "reasons": reasons or ["no problem measured"],
        "parts": {"focus": round(focus_part, 3), "exposure": round(exposure_part, 3), "stability": round(stability_part, 3)},
    }


def _better(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Is clip a the one to keep of the two?"""
    difference = a["quality"]["score"] - b["quality"]["score"]
    if abs(difference) > 0.05:
        return difference > 0
    return (a.get("pixels") or 0) >= (b.get("pixels") or 0)


def mark_near_duplicates(clips: List[Dict[str, Any]]) -> None:
    """For each pair showing the same pictures, mark the lower-scoring clip as a near-duplicate of the other.

    `clips` items need `key`, `name`, `hashes`, `quality` (from `verdict`) and may give `pixels`; adds
    `near_duplicate_of` and a reason. Close scores (within 0.05) keep the clip with more pixels, then the first.
    """
    share = THRESHOLDS["near_duplicate_share"]
    for i, a in enumerate(clips):
        for b in clips[i + 1:]:
            if a.get("near_duplicate_of") or b.get("near_duplicate_of"):
                continue
            both = min(near_duplicate_share(a["hashes"], b["hashes"]), near_duplicate_share(b["hashes"], a["hashes"]))
            if both < share:
                continue
            worse, better = (b, a) if _better(a, b) else (a, b)
            worse["near_duplicate_of"] = better["key"]
            worse["quality"]["reasons"] = [r for r in worse["quality"]["reasons"] if r != "no problem measured"] + [
                f"near-duplicate of {better['name']} ({both:.0%} of frames match)"]
            if worse["quality"]["verdict"] == "keep":
                worse["quality"]["verdict"] = "check"
