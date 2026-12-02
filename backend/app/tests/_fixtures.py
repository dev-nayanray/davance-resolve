"""Generate test fixtures on demand — called by test_phase3.py if the
fixtures are missing.

The fixtures are 3 short ffmpeg-generated clips (5s, 8s, 3s) at 640x360
30fps with sine-wave audio. They are NOT committed to the repo (the
.gitignore excludes *.mp4); the test suite regenerates them when needed.

This keeps the test suite self-contained and the repo small.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def ensure_fixtures() -> tuple[str, str, str]:
    """Generate the 3 sample clips if they don't exist. Returns their paths."""
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    clips = [
        ("clip_a.mp4", "testsrc=duration=5:size=640x360:rate=30", "sine=frequency=440:duration=5"),
        ("clip_b.mp4", "testsrc2=duration=8:size=640x360:rate=30", "sine=frequency=880:duration=8"),
        ("clip_c.mp4", "color=red:duration=3:size=640x360:rate=30", "sine=frequency=220:duration=3"),
    ]
    paths = []
    for name, video_src, audio_src in clips:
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
                timeout=60,
            )
        paths.append(str(path))
    return tuple(paths)  # type: ignore[return-value]
