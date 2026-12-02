"""Generate test fixtures on demand — called by the test suite.

The fixtures are short ffmpeg-generated clips at 640x360 30fps with sine-wave
audio. They are NOT committed to the repo (the .gitignore excludes *.mp4);
the test suite regenerates them when needed.

Fixtures:
  - clip_a.mp4, clip_b.mp4, clip_c.mp4 — 3 clean clips (5s, 8s, 3s).
  - defect_black.mp4 — a clip with 1s of black frames inserted in the middle
    (Gap F: for testing the black_frames QC check).
  - defect_loud.mp4 — a clip with audio at -10 LUFS (too loud; YouTube
    target is -14 to -16 LUFS) (Gap F: for testing the loudness QC check).
  - defect_async.mp4 — a clip with a 3-frame (0.1s at 30fps) audio offset
    (Gap F: for testing the audio_sync QC check).
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _gen_clip(name: str, video_src: str, audio_src: str, timeout: int = 60) -> str:
    """Generate a single clip if it doesn't exist. Returns its path."""
    path = FIXTURES_DIR / name
    if not path.exists() or path.stat().st_size == 0:
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", video_src,
                "-f", "lavfi", "-i", audio_src,
                "-c:v", "libx264", "-preset", "ultrafast",
                "-c:a", "aac",
                str(path),
            ],
            check=True,
            capture_output=True,
            timeout=timeout,
        )
    return str(path)


def ensure_fixtures() -> tuple[str, str, str]:
    """Generate the 3 clean sample clips if they don't exist. Returns their paths."""
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    clips = [
        ("clip_a.mp4", "testsrc=duration=5:size=640x360:rate=30", "sine=frequency=440:duration=5"),
        ("clip_b.mp4", "testsrc2=duration=8:size=640x360:rate=30", "sine=frequency=880:duration=8"),
        ("clip_c.mp4", "color=red:duration=3:size=640x360:rate=30", "sine=frequency=220:duration=3"),
    ]
    paths = [_gen_clip(name, video_src, audio_src) for name, video_src, audio_src in clips]
    return tuple(paths)  # type: ignore[return-value]


def ensure_defect_fixtures() -> tuple[str, str, str]:
    """Generate the 3 defect clips for QC testing (Gap F). Returns their paths.

    - defect_black.mp4: 5s clip with 1s of black frames in the middle (2-3s).
    - defect_loud.mp4: 5s clip with audio boosted to ~-10 LUFS (too loud).
    - defect_async.mp4: 5s clip with a 3-frame (0.1s) audio offset.
    """
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    paths = []

    # 1) defect_black.mp4: 5s testsrc, but with black frames from 2.0-3.0s.
    # Build it by concatenating: 2s testsrc + 1s black + 2s testsrc.
    black_path = FIXTURES_DIR / "defect_black.mp4"
    if not black_path.exists() or black_path.stat().st_size == 0:
        # Generate the 3 segments.
        seg1 = FIXTURES_DIR / "_seg1.mp4"
        seg2 = FIXTURES_DIR / "_seg2.mp4"
        seg3 = FIXTURES_DIR / "_seg3.mp4"
        for seg, src, dur in [
            (seg1, "testsrc=duration=2:size=640x360:rate=30", 2),
            (seg2, "color=black:duration=1:size=640x360:rate=30", 1),
            (seg3, "testsrc=duration=2:size=640x360:rate=30", 2),
        ]:
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", src,
                 "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
                 "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(seg)],
                check=True, capture_output=True, timeout=60,
            )
        # Concatenate.
        concat_list = FIXTURES_DIR / "_concat.txt"
        concat_list.write_text(f"file '{seg1.name}'\nfile '{seg2.name}'\nfile '{seg3.name}'\n")
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list),
             "-c", "copy", str(black_path)],
            check=True, capture_output=True, timeout=60,
        )
        # Clean up the segments.
        for seg in [seg1, seg2, seg3, concat_list]:
            try:
                seg.unlink()
            except OSError:
                pass
    paths.append(str(black_path))

    # 2) defect_loud.mp4: 5s clip with audio boosted (high volume → high LUFS).
    loud_path = FIXTURES_DIR / "defect_loud.mp4"
    if not loud_path.exists() or loud_path.stat().st_size == 0:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error",
             "-f", "lavfi", "-i", "testsrc=duration=5:size=640x360:rate=30",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
             "-af", "volume=10.0",  # +20 dB → very loud, ~-10 LUFS
             "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(loud_path)],
            check=True, capture_output=True, timeout=60,
        )
    paths.append(str(loud_path))

    # 3) defect_async.mp4: 5s clip with a 3-frame (0.1s) audio offset.
    # Use -af adelay to delay the audio by 100ms.
    async_path = FIXTURES_DIR / "defect_async.mp4"
    if not async_path.exists() or async_path.stat().st_size == 0:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error",
             "-f", "lavfi", "-i", "testsrc=duration=5:size=640x360:rate=30",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
             "-af", "adelay=100|100",  # 100ms delay on both channels
             "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(async_path)],
            check=True, capture_output=True, timeout=60,
        )
    paths.append(str(async_path))

    return tuple(paths)  # type: ignore[return-value]
