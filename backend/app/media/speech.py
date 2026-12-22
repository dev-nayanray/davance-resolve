"""Does a clip have speech? A rule on the sound, for telling A-roll from B-roll.

Four measures of the voice band (300–3400 Hz), all needed:
  share  — how much of the sound's energy is in the voice band;
  rhythm — how much of its loudness changes at syllable rate (2–8 times a second), in 1-second windows;
  depth  — the difference between its loud and quiet parts (log scale);
  change — how much the sound's colour changes from one moment to the next (vowels and consonants).
A steady tone, noise, wind or a beat fails at least one. Music with singing may pass: the owner's tag on the
Edit page overrides the rule either way. It does not understand words.
"""
from __future__ import annotations

import subprocess
from typing import Any, Dict, Optional

import numpy as np

METHOD = "audio rule"
RATE = 16000
HOP = 160  # 100 frames a second
WINDOW = 512
MAX_SECONDS = 120.0
THRESHOLDS = {"share": 0.40, "rhythm": 0.50, "depth": 1.0, "change": 0.10}


def _load(path: str, seconds: float) -> Optional[np.ndarray]:
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-t", f"{seconds:g}", "-vn", "-ac", "1", "-ar", str(RATE),
           "-f", "f32le", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, check=True, timeout=120).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    return np.frombuffer(raw, np.float32)


def measures(samples: np.ndarray) -> Optional[Dict[str, float]]:
    """The four measures, or None when there is (next to) no sound."""
    if samples is None or len(samples) < RATE:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(samples, WINDOW)[::HOP] * np.hanning(WINDOW)
    spectrum = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    freqs = np.fft.rfftfreq(WINDOW, 1 / RATE)
    voice = (freqs >= 300) & (freqs <= 3400)
    band = spectrum[:, voice].sum(axis=1)
    if band.max() < 1e-6:
        return None
    share = float(band.sum() / (spectrum.sum() + 1e-12))
    loudness = np.log10(band + 1e-10)
    window = 100  # one second
    ratios = []
    for start in range(0, len(loudness) - window + 1, window // 2):
        part = loudness[start:start + window]
        if part.max() < loudness.max() - 3:  # skip quiet seconds
            continue
        part = part - part.mean()
        power = np.abs(np.fft.rfft(part * np.hanning(window))) ** 2
        mod = np.fft.rfftfreq(window, HOP / RATE)
        ratios.append(power[(mod >= 2) & (mod <= 8)].sum() / (power[(mod > 0) & (mod <= 25)].sum() + 1e-12))
    shape = spectrum[:, voice] / (band[:, None] + 1e-12)
    return {
        "share": round(share, 3),
        "rhythm": round(float(np.median(ratios)) if ratios else 0.0, 3),
        "depth": round(float(np.percentile(loudness, 90) - np.percentile(loudness, 10)), 3),
        "change": round(float(np.median(np.abs(np.diff(shape, axis=0)).sum(axis=1))), 3),
    }


def judge(found: Optional[Dict[str, float]]) -> Dict[str, Any]:
    if found is None:
        return {"value": False, "source": METHOD, "detail": "no sound", "measures": None, "thresholds": dict(THRESHOLDS)}
    failed = [name for name, limit in THRESHOLDS.items() if found[name] < limit]
    detail = "speech: all four measures pass" if not failed else f"no speech: {', '.join(failed)} below the limit"
    return {"value": not failed, "source": METHOD, "detail": detail, "measures": found, "thresholds": dict(THRESHOLDS)}


def detect(path: str, has_audio: bool = True) -> Dict[str, Any]:
    """Speech in the first two minutes of the file's sound (read only)."""
    if not has_audio:
        return {"value": False, "source": METHOD, "detail": "the file has no sound", "measures": None, "thresholds": dict(THRESHOLDS)}
    samples = _load(path, MAX_SECONDS)
    if samples is None:
        return {"value": None, "source": METHOD, "detail": "the sound could not be read", "measures": None, "thresholds": dict(THRESHOLDS)}
    return judge(measures(samples))
