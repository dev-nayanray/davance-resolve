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


def cleanup_audio(
    input_path: str,
    output_path: str,
    target_lufs: float = -16.0,
    true_peak: float = -1.5,
    noise_reduction_db: float = 25.0,
) -> CleanupResult:
    """Clean up an audio file with ffmpeg (afftdn + loudnorm).

    Args:
      input_path: the source audio file (NOT modified).
      output_path: the output .wav path (in 06_AI_Assets/processed_audio/).
      target_lufs: the target integrated loudness (default -16 for YouTube).
      true_peak: the target true peak (default -1.5 dBTP).
      noise_reduction_db: the afftdn noise reduction strength (default -25 dB).

    Returns a CleanupResult. The original is NEVER modified; the output goes
    to a new file in 06_AI_Assets/processed_audio/ (per Task 03: never write
    processed audio into the original 03_Audio directory).
    """
    # Ensure the output directory exists.
    out_dir = os.path.dirname(output_path)
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    # Build the ffmpeg command:
    #   afftdn=nf=-25  → noise reduction
    #   loudnorm=I=-16:TP=-1.5:LRA=11  → EBU R128 loudness normalization
    from app.media.audio import measure_loudness

    def _result(**values) -> CleanupResult:
        return CleanupResult(input_path=input_path, output_path=output_path, target_lufs=target_lufs, **values)

    def _process(filters: str) -> Optional[str]:
        """Run ffmpeg with the given filters. Returns an error message or None."""
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-i", input_path,
            "-vn", "-af", filters,
            "-ar", "48000",  # 48kHz for video production
            "-ac", "2",       # stereo
            "-c:a", "pcm_s16le",  # 16-bit PCM (for Resolve import)
            output_path,
        ]
        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=CLEANUP_TIMEOUT_SECONDS)
        except subprocess.CalledProcessError as exc:
            return f"ffmpeg failed: {exc.stderr[:200]}"
        except subprocess.TimeoutExpired:
            return "ffmpeg timed out"
        return None

    before = measure_loudness(input_path)
    if before.silent:
        return _result(noise_reduction_applied=False, error="the recording is silent; nothing to clean up")

    # afftdn's noise floor is an absolute level. On a quiet recording the
    # voice itself sits below it and would be removed as noise, so the
    # recording is lifted towards the target first.
    gain = target_lufs - before.lufs if before.lufs is not None else 0.0
    lift = f"volume={gain:.2f}dB," if gain > 6.0 else ""
    denoise = f"afftdn=nf=-{abs(noise_reduction_db):.1f},"
    loudnorm = f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11"

    for applied, filters in ((True, lift + denoise + loudnorm), (False, lift + loudnorm)):
        error = _process(filters)
        if error:
            return _result(noise_reduction_applied=applied, error=error)
        # Measure the output to verify the clean-up did not remove the recording.
        after = measure_loudness(output_path)
        if after.lufs is not None:
            return _result(measured_lufs=after.lufs, noise_reduction_applied=applied)
        logger.warning(f"clean-up left no audible sound in {input_path}; noise reduction applied={applied}")
    return _result(noise_reduction_applied=False, error="clean-up left no audible sound; use the original audio")
