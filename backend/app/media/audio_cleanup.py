"""ffmpeg audio clean-up pipeline (Gap D).

This is the "file-based" path from the Resolve capability matrix (Gap C):
the audio clean-up is done with ffmpeg OUTSIDE Resolve, then the processed
file is imported. The original is NOT modified.

Functions:
  - cleanup_audio(input_path, output_path, target_lufs) — runs ffmpeg
    `afftdn` (noise reduction) + `loudnorm` (loudness normalization) on a
    COPY, writes to `output_path` (in `03_Audio/processed/`).
  - The output is a .wav file ready for Resolve import.

The proposal (section 7.1) says: "Audio clean-up, normalising → File-based:
ffmpeg (afftdn, loudnorm) on copies in 03_Audio/processed, then import".
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Optional

from loguru import logger


# Long interviews take minutes to process; a short limit failed them.
CLEANUP_TIMEOUT_SECONDS = 30 * 60


@dataclass
class CleanupResult:
    """The result of an audio clean-up."""

    input_path: str
    output_path: str
    target_lufs: float
    measured_lufs: Optional[float] = None
    noise_reduction_applied: bool = True
    error: Optional[str] = None
    # Adaptive noise reduction: what was measured and what was done.
    noise_floor_before_db: Optional[float] = None
    noise_floor_after_db: Optional[float] = None
    snr_before_db: Optional[float] = None
    snr_after_db: Optional[float] = None
    reduction_db: Optional[float] = None
    reduction_reason: str = ""
    reduction_rejected: bool = False  # tried, then refused because it harmed the sound
    loudness_within_1lu: Optional[bool] = None

    def report(self) -> dict:
        return {
            "noise_floor_before_db": self.noise_floor_before_db, "noise_floor_after_db": self.noise_floor_after_db,
            "snr_before_db": self.snr_before_db, "snr_after_db": self.snr_after_db,
            "reduction_db": self.reduction_db, "reason": self.reduction_reason,
            "loudness_within_1lu": self.loudness_within_1lu, "source": "measured: frame levels before and after",
        }


# A recording this far above its background is clean: noise reduction would only cost detail.
CLEAN_SNR_DB = 35.0
MIN_REDUCTION_DB = 6.0
MAX_REDUCTION_DB = 30.0
LOUDNESS_TOLERANCE_LU = 1.0


def reduction_for(snr_db: float) -> float:
    """How many dB of noise to remove: more for a noisier recording, none for a clean one."""
    if snr_db >= CLEAN_SNR_DB:
        return 0.0
    return round(min(MAX_REDUCTION_DB, max(MIN_REDUCTION_DB, 45.0 - snr_db)), 1)


def cleanup_audio(
    input_path: str,
    output_path: str,
    target_lufs: float = -16.0,
    true_peak: float = -1.5,
    noise_reduction_db: Optional[float] = None,
) -> CleanupResult:
    """Clean up an audio file with ffmpeg: adaptive noise reduction, then loudness to the target.

    The noise reduction is set from the recording: its background level becomes afftdn's
    noise floor, and its strength follows how far the sound stands above that background
    (none at all for a clean recording). afftdn's own noise tracking (tn=1) is not used: on speech it
    followed the voice and removed nothing (measured in Phase 8), so the measured floor is given instead.
    It is kept only if the sound afterwards stands at least as far above the background as
    before; otherwise the clip is only brought to loudness. `noise_reduction_db` forces a
    strength (tests and manual use).

    The original is NEVER modified; the output goes to a new file.
    """
    from app.media import activity
    from app.media.audio import measure_loudness

    out_dir = os.path.dirname(output_path)
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    def _process(source: str, filters: str, target: str) -> Optional[str]:
        """Run ffmpeg with the given filters. Returns an error message or None."""
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-i", source, "-vn", "-af", filters,
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", target,
        ]
        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=CLEANUP_TIMEOUT_SECONDS)
        except subprocess.CalledProcessError as exc:
            return f"ffmpeg failed: {exc.stderr[:200]}"
        except subprocess.TimeoutExpired:
            return "ffmpeg timed out"
        return None

    result = CleanupResult(input_path=input_path, output_path=output_path, target_lufs=target_lufs)
    before = measure_loudness(input_path)
    if before.silent:
        result.noise_reduction_applied = False
        result.error = "the recording is silent; nothing to clean up"
        return result
    sound = activity.analyse(input_path)
    result.noise_floor_before_db = round(sound.floor_db, 1)
    result.snr_before_db = round(sound.snr_db, 1)

    # afftdn's noise floor is an absolute level. A quiet recording is lifted towards the
    # target first, so the floor moves up by the same gain.
    gain = target_lufs - before.lufs if before.lufs is not None else 0.0
    lifted = gain > 6.0
    lift = f"volume={gain:.2f}dB," if lifted else ""
    floor = sound.floor_db + (gain if lifted else 0.0)
    strength = noise_reduction_db if noise_reduction_db is not None else reduction_for(sound.snr_db)
    loudnorm = f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11"

    # Step 1, judged on its own: noise reduction. The loudness step that follows also compresses the
    # dynamics, so judging both together would blame the noise reduction for the compression.
    source, chain = input_path, lift
    denoised = output_path + ".denoised.wav"
    if strength and strength > 0:
        nf = min(-20.0, max(-80.0, floor))
        error = _process(input_path, f"{lift}afftdn=nr={strength:.1f}:nf={nf:.1f}", denoised)
        after = measure_loudness(denoised) if error is None else None
        cleaned = activity.analyse(denoised) if after is not None and after.lufs is not None else None
        if error:
            result.reduction_reason = f"noise reduction failed ({error}); skipped"
            result.reduction_rejected = True
        elif cleaned is None:
            logger.warning(f"noise reduction left no audible sound in {input_path}")
            result.reduction_reason = "noise reduction removed the recording itself; skipped"
            result.reduction_rejected = True
        elif cleaned.snr_db < sound.snr_db - 1.0:
            result.reduction_reason = (f"noise reduction made the sound less clear ({sound.snr_db:.0f} -> "
                                       f"{cleaned.snr_db:.0f} dB above the background); skipped")
            result.reduction_rejected = True
        else:
            source, chain = denoised, ""
            result.reduction_db = strength
            result.noise_floor_after_db = round(cleaned.floor_db - (gain if lifted else 0.0), 1)
            result.snr_after_db = round(cleaned.snr_db, 1)
            result.reduction_reason = (f"{strength:g} dB reduction for a recording {sound.snr_db:.0f} dB above its "
                                       f"background (floor {sound.floor_db:.0f} dBFS)")
    else:
        result.reduction_reason = f"clean recording ({sound.snr_db:.0f} dB above its background); no noise reduction"
    result.noise_reduction_applied = source == denoised

    # Step 2: loudness.
    try:
        error = _process(source, chain + loudnorm, output_path)
    finally:
        if os.path.exists(denoised) and source != denoised:
            os.remove(denoised)
    if os.path.exists(denoised):
        os.remove(denoised)
    if error:
        result.error = error
        return result
    after = measure_loudness(output_path)
    if after.lufs is None:
        result.noise_reduction_applied = False
        result.error = "clean-up left no audible sound; use the original audio"
        return result
    result.measured_lufs = after.lufs
    _correct_loudness(result, _process)
    return result


def _correct_loudness(result: CleanupResult, process) -> None:
    """loudnorm in one pass can miss on short clips: bring the file within 1 LU with plain gain."""
    from app.media.audio import measure_loudness

    miss = result.target_lufs - (result.measured_lufs or result.target_lufs)
    if abs(miss) <= LOUDNESS_TOLERANCE_LU:
        result.loudness_within_1lu = True
        return
    fixed = result.output_path + ".gain.wav"
    if process(result.output_path, f"volume={miss:.2f}dB,alimiter=limit=0.84:level=disabled", fixed) is None:
        after = measure_loudness(fixed)
        if after.lufs is not None:
            os.replace(fixed, result.output_path)
            result.measured_lufs = after.lufs
    if os.path.exists(fixed):
        os.remove(fixed)
    result.loudness_within_1lu = abs(result.target_lufs - result.measured_lufs) <= LOUDNESS_TOLERANCE_LU
