"""Color analysis helpers — FFmpeg frame sampling + numpy/opencv.

These functions produce MEASURED values with provenance `source: "ffmpeg"`
(for frame sampling) or `source: "librosa"` (audio-related). The LLM cannot
invent color/exposure values — A04 must call these functions and the result
carries `source` for the source-of-truth validator.

Functions:
  - sample_frame(file_path, time_seconds) → numpy array (BGR)
  - compute_exposure(frame) → {mean_luminance, std_luminance}
  - compute_white_balance(frame) → {r_g_ratio, b_g_ratio}
  - compute_histogram_stats(frame) → {shadow_ratio, mid_ratio, highlight_ratio}
  - detect_clip_flash(file_path) → bool (scene-flash detection)

Hard rules:
  - Reads originals only (frame sampling uses ffmpeg with -ss seek).
  - Never invents exposure/scopes — numpy/opencv is the only source.
  - On failure, returns null values (not zeros) with an error detail.
"""
from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, Optional

import numpy as np
from loguru import logger


@dataclass
class ColorAnalysis:
    """The result of color analysis on a single frame."""

    mean_luminance: Optional[float]   # 0..255
    std_luminance: Optional[float]    # 0..255
    r_g_ratio: Optional[float]        # red / green channel means
    b_g_ratio: Optional[float]        # blue / green channel means
    shadow_ratio: Optional[float]     # fraction of pixels < 64
    mid_ratio: Optional[float]        # fraction of pixels 64..192
    highlight_ratio: Optional[float]  # fraction of pixels > 192
    width: Optional[int] = None
    height: Optional[int] = None
    error: Optional[str] = None

    def to_sourced(self) -> Dict[str, Any]:
        """Return as SourcedValue dicts (source='ffmpeg') for the agent schema."""
        return {
            "mean_luminance": {"value": self.mean_luminance, "source": "ffmpeg", "detail": f"numpy.mean(luma){'; error=' + self.error if self.error else ''}"},
            "std_luminance": {"value": self.std_luminance, "source": "ffmpeg", "detail": "numpy.std(luma)"},
            "r_g_ratio": {"value": self.r_g_ratio, "source": "ffmpeg", "detail": "R/G channel means"},
            "b_g_ratio": {"value": self.b_g_ratio, "source": "ffmpeg", "detail": "B/G channel means"},
            "shadow_ratio": {"value": self.shadow_ratio, "source": "ffmpeg", "detail": "pixels < 64"},
            "mid_ratio": {"value": self.mid_ratio, "source": "ffmpeg", "detail": "pixels 64..192"},
            "highlight_ratio": {"value": self.highlight_ratio, "source": "ffmpeg", "detail": "pixels > 192"},
        }


def sample_frame(file_path: str, time_seconds: float = 1.0, max_width: int = 320) -> Optional[np.ndarray]:
    """Extract a single downscaled frame at `time_seconds` as a numpy array (BGR).

    Uses ffmpeg with -ss seek (fast). Returns None on failure.
    """
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = tmp.name
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-ss", str(max(0.0, time_seconds)),
        "-i", file_path,
        "-frames:v", "1",
        "-vf", f"scale={max_width}:-2",
        tmp_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"frame sample failed for {file_path}: {exc!r}")
        return None
    try:
        import cv2
        frame = cv2.imread(tmp_path)
        return frame
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"cv2 read failed: {exc!r}")
        return None
    finally:
        try:
            import os
            os.unlink(tmp_path)
        except OSError:
            pass


def analyze_color(file_path: str, time_seconds: float = 1.0) -> ColorAnalysis:
    """Sample a frame and compute color/exposure stats.

    Returns a ColorAnalysis with `source: "ffmpeg"` provenance. On failure,
    returns null values with an error detail (the source-of-truth validator
    treats the analysis as failed but not invented).
    """
    frame = sample_frame(file_path, time_seconds)
    if frame is None or frame.size == 0:
        return ColorAnalysis(
            mean_luminance=None, std_luminance=None,
            r_g_ratio=None, b_g_ratio=None,
            shadow_ratio=None, mid_ratio=None, highlight_ratio=None,
            error="frame sample failed",
        )
    try:
        h, w = frame.shape[:2]
        # BGR → luminance (BT.601): 0.299 R + 0.587 G + 0.114 B.
        b, g, r = frame[:, :, 0].astype(np.float32), frame[:, :, 1].astype(np.float32), frame[:, :, 2].astype(np.float32)
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        mean_lum = float(np.mean(luma))
        std_lum = float(np.std(luma))
        r_g = float(np.mean(r) / np.mean(g)) if np.mean(g) > 0 else None
        b_g = float(np.mean(b) / np.mean(g)) if np.mean(g) > 0 else None
        # Histogram buckets.
        total = luma.size
        shadow = float(np.sum(luma < 64) / total)
        mid = float(np.sum((luma >= 64) & (luma < 192)) / total)
        highlight = float(np.sum(luma >= 192) / total)
        return ColorAnalysis(
            mean_luminance=mean_lum,
            std_luminance=std_lum,
            r_g_ratio=r_g,
            b_g_ratio=b_g,
            shadow_ratio=shadow,
            mid_ratio=mid,
            highlight_ratio=highlight,
            width=int(w),
            height=int(h),
        )
    except Exception as exc:  # noqa: BLE001
        return ColorAnalysis(
            mean_luminance=None, std_luminance=None,
            r_g_ratio=None, b_g_ratio=None,
            shadow_ratio=None, mid_ratio=None, highlight_ratio=None,
            error=f"{exc!r}",
        )


# ─── Built-in LUT library (a small allow-list) ────────────────────────────


# These are recognized LUTs the system can recommend. A04 produces LUT
# suggestions from this list; the controller verifies on-station that the
# LUT file is present (or the owner supplies it). The LLM cannot invent LUT
# names that aren't in this list.
KNOWN_LUTS = {
    "Rec709": {"type": "1D", "purpose": "standard display", "built_in": True},
    "Rec709-Log": {"type": "1D", "purpose": "log to Rec709 conversion", "built_in": True},
    "ACEScct": {"type": "1D", "purpose": "ACES color space", "built_in": True},
    "Alexa-LogC": {"type": "1D", "purpose": "ARRI Alexa LogC", "built_in": True},
    "Sony-SLog3": {"type": "1D", "purpose": "Sony S-Log3", "built_in": True},
    "Cinematic-Teal-Orange": {"type": "3D", "purpose": "creative teal-orange look", "built_in": False, "source": "owner-supplied"},
    "Documentary-Natural": {"type": "3D", "purpose": "natural documentary look", "built_in": False, "source": "owner-supplied"},
}


def is_known_lut(name: str) -> bool:
    """Return True if the LUT name is in the recognized allow-list."""
    return name in KNOWN_LUTS


def recommend_lut_for_analysis(analysis: ColorAnalysis, project_type: str = "youtube_essay") -> list[str]:
    """Recommend 0–3 LUTs based on the color analysis + project type.

    Deterministic heuristic — no LLM. A04 can refine this with an LLM in Phase 5+.
    """
    if analysis.error or analysis.mean_luminance is None:
        return []  # cannot recommend without analysis
    recommendations = []
    # Always recommend Rec709 as a base (standard display).
    recommendations.append("Rec709")
    # If the footage is dark (mean luma < 80), suggest a log conversion for recovery.
    if analysis.mean_luminance < 80.0:
        recommendations.append("Rec709-Log")
    # For documentary-style projects, prefer a natural look.
    if project_type in {"documentary", "tutorial"}:
        recommendations.append("Documentary-Natural")
    # For youtube_essay, a cinematic teal-orange is a common creative choice.
    elif project_type == "youtube_essay":
        recommendations.append("Cinematic-Teal-Orange")
    # Cap at 3.
    return recommendations[:3]
