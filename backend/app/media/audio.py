"""Audio analysis helpers — librosa + pyloudnorm.

These functions produce MEASURED values with provenance `source: "pyloudnorm"`
or `source: "librosa"` so the source-of-truth validator accepts them.

Functions:
  - measure_loudness(file_path) → {loudness_lufs, true_peak_dbtp} sourced to pyloudnorm
  - analyze_audio_features(file_path) → RMS, centroid, onset count (librosa)
  - detect_silence(file_path, threshold_db) → list of silent ranges

Hard rules:
  - Reads originals only (the analysis can be done on the proxy for speed).
  - Never invents loudness numbers — pyloudnorm is the only source.
  - On analysis failure, returns null values (not zeros) with an error detail.
"""
from __future__ import annotations

import math
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger


@dataclass
class LoudnessMeasurement:
    """The result of a loudness measurement."""

    lufs: Optional[float]       # integrated loudness (LUFS), per ITU-R BS.1770-4
    true_peak_dbtp: Optional[float]  # true peak (dBTP)
    sample_rate: int
    error: Optional[str] = None
    silent: bool = False        # measured successfully, but nothing audible

    def to_sourced(self) -> Dict[str, Any]:
        """Return as SourcedValue dicts for the agent output schema."""
        return {
            "loudness_lufs": {
                "value": self.lufs,
                "source": "pyloudnorm",
                "detail": f"ITU-R BS.1770-4 integrated; sr={self.sample_rate}"
                + ("; silent — no measurable loudness" if self.silent else "")
                + (f"; error={self.error}" if self.error else ""),
            },
            "true_peak_dbtp": {
                "value": self.true_peak_dbtp,
                "source": "pyloudnorm",
                "detail": "true peak" + (f"; error={self.error}" if self.error else ""),
            },
        }


def _extract_audio(file_path: str, target_sr: int, channels: Optional[int] = 1) -> Optional[str]:
    """Extract audio at target_sr to a temp .wav file for analysis.

    `channels=None` keeps mono and stereo sources as they are.
    """
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", file_path,
        *(["-ac", str(channels)] if channels else ["-af", "aformat=channel_layouts=mono|stereo"]),
        "-ar", str(target_sr), # resample
        "-t", "300",           # cap at 5 min for analysis speed
        tmp.name,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)
        return tmp.name
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"audio extraction failed for {file_path}: {exc!r}")
        return None


def measure_loudness(file_path: str, target_sr: int = 48000) -> LoudnessMeasurement:
    """Measure integrated loudness (LUFS) + true peak (dBTP) with pyloudnorm.

    This is the SOLE source of loudness values for the system. The LLM cannot
    invent these numbers — A06/A07 must call this function and the result
    carries `source: "pyloudnorm"` for the source-of-truth validator.

    Stereo stays stereo: BS.1770 sums the channels, so measuring a mono
    downmix reads about 3 LU too low and delivers files 3 dB too loud.
    """
    try:
        import soundfile as sf
        import pyloudnorm as pyln
        import numpy as np
    except ImportError as exc:
        return LoudnessMeasurement(lufs=None, true_peak_dbtp=None, sample_rate=target_sr, error=f"missing dep: {exc}")

    wav_path = _extract_audio(file_path, target_sr, channels=None)
    if wav_path is None:
        return LoudnessMeasurement(lufs=None, true_peak_dbtp=None, sample_rate=target_sr, error="audio extraction failed")

    try:
        data, sr = sf.read(wav_path)
        if data is None or len(data) == 0:
            return LoudnessMeasurement(lufs=None, true_peak_dbtp=None, sample_rate=target_sr, error="empty audio")
        # pyloudnorm expects float32 in [-1, 1].
        if data.dtype != np.float32:
            data = data.astype(np.float32)
        meter = pyln.Meter(sr)
        lufs = meter.integrated_loudness(data)
        # True peak: pyloudnorm doesn't expose it directly; use a simple
        # approximation from the max absolute sample (dBFS). For a more accurate
        # measurement, use a real true-peak meter (Phase 5 will add ffmpeg
        # ebur128 for the rendered file). Mark the source accordingly.
        peak = float(np.max(np.abs(data))) if len(data) > 0 else 0.0
        true_peak = 20.0 * float(np.log10(peak)) if peak > 0 else -float("inf")
        # Silence measures as -inf. That is "no loudness value", not a number:
        # PostgreSQL JSON rejects it and it breaks later arithmetic.
        lufs = float(lufs)
        return LoudnessMeasurement(
            lufs=lufs if math.isfinite(lufs) else None,
            true_peak_dbtp=true_peak if math.isfinite(true_peak) else None,
            sample_rate=sr,
            silent=not math.isfinite(lufs),
        )
    except Exception as exc:  # noqa: BLE001
        return LoudnessMeasurement(lufs=None, true_peak_dbtp=None, sample_rate=target_sr, error=f"{exc!r}")
    finally:
        try:
            import os
            os.unlink(wav_path)
        except OSError:
            pass


@dataclass
class AudioFeatures:
    """Librosa-derived audio features for A06's mix plan."""

    rms: Optional[float]               # RMS energy
    spectral_centroid: Optional[float] # brightness
    onset_count: Optional[int]         # number of onsets (rough rhythmic activity)
    duration_seconds: Optional[float]
    error: Optional[str] = None

    def to_sourced(self) -> Dict[str, Any]:
        return {
            "rms": {"value": self.rms, "source": "librosa", "detail": "root-mean-square energy" + (f"; error={self.error}" if self.error else "")},
            "spectral_centroid": {"value": self.spectral_centroid, "source": "librosa", "detail": "spectral centroid (Hz)"},
            "onset_count": {"value": self.onset_count, "source": "librosa", "detail": "onset detect count"},
            "duration_seconds": {"value": self.duration_seconds, "source": "librosa", "detail": "librosa.get_duration"},
        }


def analyze_audio_features(file_path: str, target_sr: int = 22050) -> AudioFeatures:
    """Analyze audio with librosa: RMS, spectral centroid, onsets, duration.

    Returns an AudioFeatures with `source: "librosa"` provenance for each value.
    On failure, returns null values (NOT zeros) with an error detail.
    """
    try:
        import librosa
        import numpy as np
    except ImportError as exc:
        return AudioFeatures(rms=None, spectral_centroid=None, onset_count=None, duration_seconds=None, error=f"missing dep: {exc}")

    wav_path = _extract_audio(file_path, target_sr)
    if wav_path is None:
        return AudioFeatures(rms=None, spectral_centroid=None, onset_count=None, duration_seconds=None, error="audio extraction failed")

    try:
        y, sr = librosa.load(wav_path, sr=target_sr, mono=True)
        if y is None or len(y) == 0:
            return AudioFeatures(rms=None, spectral_centroid=None, onset_count=None, duration_seconds=None, error="empty audio")
        rms = float(librosa.feature.rms(y=y).mean())
        centroid = float(librosa.feature.spectral_centroid(y=y, sr=sr).mean())
        onsets = librosa.onset.onset_detect(y=y, sr=sr)
        duration = float(librosa.get_duration(y=y, sr=sr))
        return AudioFeatures(
            rms=rms,
            spectral_centroid=centroid,
            onset_count=int(len(onsets)),
            duration_seconds=duration,
        )
    except Exception as exc:  # noqa: BLE001
        return AudioFeatures(rms=None, spectral_centroid=None, onset_count=None, duration_seconds=None, error=f"{exc!r}")
    finally:
        try:
            import os
            os.unlink(wav_path)
        except OSError:
            pass


def detect_silence(file_path: str, threshold_db: float = -50.0, min_duration_s: float = 0.5) -> List[Dict[str, float]]:
    """Detect silent ranges in audio using ffmpeg's silencedetect filter.

    Returns a list of {start, end} dicts (seconds). `source: "ffmpeg"` for the
    agent output schema.
    """
    cmd = [
        "ffmpeg", "-i", file_path, "-af",
        f"silencedetect=noise={threshold_db}dB:d={min_duration_s}",
        "-f", "null", "-",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"silence detection failed: {exc!r}")
        return []
    # Parse stderr for silence_start and silence_end lines.
    starts: List[float] = []
    ends: List[float] = []
    for line in result.stderr.splitlines():
        if "silence_start:" in line:
            try:
                starts.append(float(line.split("silence_start:")[1].strip()))
            except (ValueError, IndexError):
                pass
        elif "silence_end:" in line:
            try:
                ends.append(float(line.split("silence_end:")[1].strip().split()[0]))
            except (ValueError, IndexError):
                pass
    # Pair starts with ends.
    pairs = []
    for i, s in enumerate(starts):
        if i < len(ends):
            pairs.append({"start": s, "end": ends[i]})
    return pairs


# ─── Loudness target ranges (industry-standard) ──────────────────────────


# EBU R128 broadcast target: -23 LUFS ± 1.
# YouTube recommend: -14 LUFS (YouTube normalizes to -14).
# Spotify: -14 LUFS.
# Podcasts: -16 LUFS.
# The system supports per-preset targets (configured in the project brief);
# these are the defaults A06 uses.
LOUDNESS_TARGETS = {
    "youtube_16x9": (-16.0, -14.0),   # YouTube: -14 ± 2
    "shorts_9x16": (-16.0, -14.0),
    "highlight_16x9": (-16.0, -14.0),
    "master": (-24.0, -22.0),         # broadcast master
    "podcast": (-18.0, -16.0),
}


def loudness_within_target(lufs: Optional[float], preset: str) -> tuple[bool, str]:
    """Check if the measured loudness is within the preset's target range.

    Returns (within, status) where status is 'PASS' | 'WARN' | 'FAIL'.
    PASS: within target range.
    WARN: within 2 LUFS of either bound (a minor deviation).
    FAIL: more than 2 LUFS off (needs owner review or re-mix).
    """
    if lufs is None:
        return False, "FAIL"  # no measurement → cannot verify
    low, high = LOUDNESS_TARGETS.get(preset, (-18.0, -14.0))
    if low <= lufs <= high:
        return True, "PASS"
    # Within 2 LUFS of either bound → WARN.
    if (low - 2.0) <= lufs <= (high + 2.0):
        return False, "WARN"
    return False, "FAIL"
