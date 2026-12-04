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


@dataclass
class CleanupResult:
    """The result of an audio clean-up."""

    input_path: str
    output_path: str
    target_lufs: float
    measured_lufs: Optional[float] = None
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
    af = f"afftdn=nf=-{abs(noise_reduction_db):.1f},loudnorm=I={target_lufs}:TP={true_peak}:LRA=11"
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", input_path,
        "-af", af,
        "-ar", "48000",  # 48kHz for video production
        "-ac", "2",       # stereo
        "-c:a", "pcm_s16le",  # 16-bit PCM (for Resolve import)
        output_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)
    except subprocess.CalledProcessError as exc:
        return CleanupResult(
            input_path=input_path, output_path=output_path, target_lufs=target_lufs,
            error=f"ffmpeg failed: {exc.stderr[:200]}",
        )
    except subprocess.TimeoutExpired:
        return CleanupResult(
            input_path=input_path, output_path=output_path, target_lufs=target_lufs,
            error="ffmpeg timed out",
        )

    # Measure the output loudness (to verify the clean-up worked).
    from app.media.audio import measure_loudness
    measurement = measure_loudness(output_path)
    return CleanupResult(
        input_path=input_path,
        output_path=output_path,
        target_lufs=target_lufs,
        measured_lufs=measurement.lufs,
    )
