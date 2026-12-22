"""Where in a recording there is sound, and how far it stands above the background.

Measured on the level of the sound in short frames (50 ms):
  floor  — the background noise: the 10th percentile of the frame levels;
  level  — the loud parts: the 95th percentile;
  snr    — level minus floor, in dB (how clean the recording is);
  segments — the stretches that stand well above the floor, joined across short pauses.

It does not understand words: the segments are "something louder than the background is
happening", which in an interview is the voice. Used to set noise reduction from the
recording itself, to find the pauses where ambient sound may play, to time subtitles that
come without times, and to check subtitle timing against the finished sound.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

RATE = 16000
FRAME_SECONDS = 0.05
SILENT_DB = -90.0
# A stretch counts when it is this far above the floor (or half the snr, if that is more).
MIN_RISE_DB = 10.0
JOIN_SECONDS = 0.35   # pauses shorter than this are part of the same stretch
MIN_SECONDS = 0.20    # shorter blips are ignored

Segment = Tuple[float, float]


@dataclass
class Activity:
    duration: float
    floor_db: float
    level_db: float
    snr_db: float
    threshold_db: float
    segments: List[Segment] = field(default_factory=list)

    @property
    def silent(self) -> bool:
        return self.level_db <= SILENT_DB + 1

    def to_dict(self) -> dict:
        return {
            "duration": round(self.duration, 3), "floor_db": round(self.floor_db, 1),
            "level_db": round(self.level_db, 1), "snr_db": round(self.snr_db, 1),
            "threshold_db": round(self.threshold_db, 1), "segments": [[round(s, 2), round(e, 2)] for s, e in self.segments],
            "source": "measured: frame levels",
        }


def load(path: str, start: float = 0.0, length: Optional[float] = None) -> Optional[np.ndarray]:
    """The sound as mono samples at 16 kHz, or None when ffmpeg cannot read any."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, check=True, timeout=600).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    samples = np.frombuffer(raw, np.float32)
    return samples if len(samples) else None


def frame_levels(samples: np.ndarray) -> np.ndarray:
    """The level of each 50 ms frame, in dBFS (RMS)."""
    size = int(RATE * FRAME_SECONDS)
    count = len(samples) // size
    if count == 0:
        return np.array([SILENT_DB])
    frames = samples[: count * size].reshape(count, size).astype(np.float64)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    return np.maximum(20 * np.log10(rms + 1e-12), SILENT_DB)


def segments_from_levels(levels: np.ndarray, threshold: float) -> List[Segment]:
    loud = levels > threshold
    found: List[List[float]] = []
    for index, is_loud in enumerate(loud):
        if not is_loud:
            continue
        start, end = index * FRAME_SECONDS, (index + 1) * FRAME_SECONDS
        if found and start - found[-1][1] <= JOIN_SECONDS:
            found[-1][1] = end
        else:
            found.append([start, end])
    return [(round(s, 3), round(e, 3)) for s, e in found if e - s >= MIN_SECONDS]


def analyse_samples(samples: Optional[np.ndarray]) -> Activity:
    if samples is None or len(samples) == 0:
        return Activity(0.0, SILENT_DB, SILENT_DB, 0.0, SILENT_DB, [])
    levels = frame_levels(samples)
    floor = float(np.percentile(levels, 10))
    level = float(np.percentile(levels, 95))
    snr = level - floor
    threshold = floor + max(MIN_RISE_DB, snr / 2.0)
    segments = segments_from_levels(levels, threshold) if level > SILENT_DB + 1 else []
    return Activity(len(samples) / RATE, floor, level, snr, threshold, segments)


def analyse(path: str, start: float = 0.0, length: Optional[float] = None) -> Activity:
    return analyse_samples(load(path, start, length))


def overlap(a: Segment, segments: List[Segment]) -> float:
    """Seconds of `a` covered by the segments."""
    return sum(max(0.0, min(a[1], e) - max(a[0], s)) for s, e in segments)


def gaps(segments: List[Segment], total: float, shortest: float) -> List[Segment]:
    """The stretches between segments (and at the ends) at least `shortest` seconds long."""
    found, cursor = [], 0.0
    for s, e in sorted(segments):
        if s - cursor >= shortest:
            found.append((round(cursor, 3), round(s, 3)))
        cursor = max(cursor, e)
    if total - cursor >= shortest:
        found.append((round(cursor, 3), round(total, 3)))
    return found
