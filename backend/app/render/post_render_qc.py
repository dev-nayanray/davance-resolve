"""Post-render QC — real ffmpeg checks on the RENDERED file.

Runs AFTER the render completes (workflow stage 14). Each check uses a real
deterministic tool:

  - file_exists        — file exists on disk + non-zero size (existence)
  - render_complete    — first/middle/last frames are non-black (ffmpeg)
  - black_frames       — ffmpeg blackdetect (count of black-frame ranges)
  - freeze_frames      — ffmpeg freezedetect (count of frozen-frame ranges)
  - audio_sync         — audio duration ≈ video duration (ffprobe)
  - loudness_lufs      — pyloudnorm integrated loudness
  - true_peak_dbtp     — pyloudnorm true peak
  - corrupt_file       — ffmpeg decode test (full decode, no error)
  - resolution         — ffprobe width x height matches preset
  - frame_rate         — ffprobe fps matches preset
  - aspect_ratio       — ffprobe AR matches preset
  - checksum_sha256    — sha256 of the file (sha256)

Every check is a QCCheck row with a deterministic `tool` source so the
source-of-truth validator accepts it. The LLM cannot invent QC values.

QC statuses: PASS | PASS_WITH_WARNINGS | FAIL | NEEDS_OWNER_REVIEW.
QC FAIL creates a correction task for the responsible agent; after 2 failed
correction rounds → NEEDS_REVIEW. Rights failures follow a separate A08 path.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger

from app.media.audio import measure_loudness, loudness_within_target
from app.render.presets import RenderPreset, get_preset


def _qc(name: str, tool: str, measured: Any, threshold: Any, passed: bool, detail: str = "") -> Dict[str, Any]:
    """Build a QC check row."""
    return {
        "name": name,
        "tool": tool,
        "measured": measured,
        "threshold": threshold,
        "passed": passed,
        "detail": detail or None,
    }


def _ffprobe(file_path: str) -> Dict[str, Any]:
    """Run ffprobe on the rendered file."""
    from app.media.engine import _run_ffprobe
    return _run_ffprobe(file_path)


def _detect_black_frames(file_path: str, pixel_threshold: float = 0.10, min_duration_s: float = 0.5) -> Optional[List[Dict[str, float]]]:
    """Detect black-frame ranges with ffmpeg blackdetect."""
    cmd = [
        "ffmpeg", "-i", file_path, "-vf",
        f"blackdetect=d={min_duration_s}:pix_th={pixel_threshold}",
        "-f", "null", "-",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"blackdetect failed: {exc!r}")
        return None
    if result.returncode != 0:
        logger.warning(f"blackdetect exited {result.returncode}: {result.stderr[-500:]}")
        return None
    black_ranges: List[Dict[str, float]] = []
    for line in result.stderr.splitlines():
        if "black_start:" in line and "black_end:" in line:
            try:
                start = float(line.split("black_start:")[1].split()[0])
                end = float(line.split("black_end:")[1].split()[0])
                black_ranges.append({"start": start, "end": end})
            except (ValueError, IndexError):
                pass
    return black_ranges


def _detect_freeze_frames(file_path: str, threshold_db: float = -40.0, min_duration_s: float = 0.5) -> Optional[List[Dict[str, float]]]:
    """Detect frozen-frame ranges with ffmpeg freezedetect."""
    cmd = [
        "ffmpeg", "-i", file_path, "-vf",
        f"freezedetect=n=-{abs(threshold_db)}dB:d={min_duration_s}",
        "-f", "null", "-",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"freezedetect failed: {exc!r}")
        return None
    if result.returncode != 0:
        logger.warning(f"freezedetect exited {result.returncode}: {result.stderr[-500:]}")
        return None
    freeze_ranges: List[Dict[str, float]] = []
    starts: List[float] = []
    ends: List[float] = []
    for line in result.stderr.splitlines():
        if "lavfi.freezedetect.freeze_start:" in line:
            try:
                starts.append(float(line.split("freeze_start:")[1].strip()))
            except (ValueError, IndexError):
                pass
        elif "lavfi.freezedetect.freeze_end:" in line:
            try:
                ends.append(float(line.split("freeze_end:")[1].strip()))
            except (ValueError, IndexError):
                pass
    for i, s in enumerate(starts):
        if i < len(ends):
            freeze_ranges.append({"start": s, "end": ends[i]})
    return freeze_ranges


def _decode_test(file_path: str) -> bool:
    """Run a full ffmpeg decode test; returns True if no decode error."""
    cmd = ["ffmpeg", "-v", "error", "-i", file_path, "-f", "null", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        return result.returncode == 0 and not result.stderr.strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"decode test failed: {exc!r}")
        return False


def _sample_frame_nonblack(file_path: str, time_seconds: float) -> bool:
    """Sample a frame at time_seconds and check it's not all-black.

    Uses ffmpeg to extract a frame and PIL/numpy to check the mean luminance.
    """
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = tmp.name
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-ss", str(max(0.0, time_seconds)),
        "-i", file_path,
        "-frames:v", "1",
        tmp_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
    except Exception:  # noqa: BLE001
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return False
    try:
        import numpy as np
        from PIL import Image
        with Image.open(tmp_path) as img:
            arr = np.array(img.convert("L"))
            mean = float(arr.mean())
            return mean > 5.0  # not all-black
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"frame sample failed: {exc!r}")
        return False
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def post_render_qc(
    file_path: str,
    preset_name: str,
    expected_duration: Optional[float] = None,
    loudness_target_preset: Optional[str] = None,
    expect_silent: bool = False,
) -> Dict[str, Any]:
    """Run the full post-render QC suite on a rendered file.

    `expect_silent` is set when the owner approved a video without sound:
    silence is then the correct result and any sound is the fault.

    Returns a dict with:
      - qc_report: list of QCCheck rows (each with a deterministic tool source)
      - qc_status: PASS | PASS_WITH_WARNINGS | FAIL | NEEDS_OWNER_REVIEW
      - technical_errors: list of error strings
      - delivery_readiness: READY | NOT_READY
    """
    preset = get_preset(preset_name)
    checks: List[Dict[str, Any]] = []
    technical_errors: List[str] = []

    # 1) File exists + non-zero size.
    exists = os.path.isfile(file_path) and os.path.getsize(file_path) > 0
    checks.append(_qc("file_exists", "existence", exists, True, exists))
    if not exists:
        technical_errors.append(f"file does not exist or is empty: {file_path}")
        # Cannot run further checks; bail out.
        return {
            "qc_report": checks,
            "qc_status": "FAIL",
            "technical_errors": technical_errors,
            "delivery_readiness": "NOT_READY",
        }

    # 2) ffprobe the rendered file.
    try:
        probe = _ffprobe(file_path)
    except Exception as exc:  # noqa: BLE001
        technical_errors.append(f"ffprobe failed: {exc!r}")
        checks.append(_qc("ffprobe_readable", "ffprobe", False, True, False, str(exc)))
        return {
            "qc_report": checks,
            "qc_status": "FAIL",
            "technical_errors": technical_errors,
            "delivery_readiness": "NOT_READY",
        }
    fmt = probe.get("format", {})
    streams = probe.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    # 3) Resolution check.
    width = int(video_stream.get("width", 0)) if video_stream else 0
    height = int(video_stream.get("height", 0)) if video_stream else 0
    res_ok = (width == preset.width and height == preset.height)
    checks.append(_qc("resolution", "ffprobe", f"{width}x{height}", f"{preset.width}x{preset.height}", res_ok))
    if not res_ok:
        technical_errors.append(f"resolution {width}x{height} != {preset.width}x{preset.height}")

    # 4) Frame rate check.
    fps = 0.0
    if video_stream:
        fr_str = video_stream.get("r_frame_rate", "0/1")
        try:
            num, den = fr_str.split("/")
            fps = float(num) / float(den) if float(den) != 0 else 0.0
        except (ValueError, ZeroDivisionError):
            fps = 0.0
    fps_ok = abs(fps - preset.fps) < 0.5
    checks.append(_qc("frame_rate", "ffprobe", fps, f"{preset.fps}±0.5", fps_ok))
    if not fps_ok:
        technical_errors.append(f"fps {fps} != {preset.fps}")

    # 5) Aspect ratio check (cross-multiplication).
    from math import gcd
    try:
        tar_num, tar_den = (int(x) for x in f"{preset.width}:{preset.height}".split(":"))
    except (ValueError, AttributeError):
        tar_num, tar_den = 16, 9
    ar_ok = (width * tar_den == height * tar_num) if width > 0 and height > 0 else False
    checks.append(_qc("aspect_ratio", "ffprobe", f"{width}:{height}", f"{preset.width}:{preset.height}", ar_ok))
    if not ar_ok:
        technical_errors.append(f"aspect {width}:{height} != {preset.width}:{preset.height}")

    # 6) Duration sanity.
    duration = float(fmt.get("duration", 0.0)) if fmt.get("duration") else 0.0
    dur_ok = duration > 0
    if expected_duration is not None:
        dur_ok = dur_ok and abs(duration - expected_duration) < max(2.0, expected_duration * 0.1)
    checks.append(_qc("duration", "ffprobe", duration, f">0{(f' and ≈{expected_duration}' if expected_duration else '')}", dur_ok))
    if not dur_ok:
        technical_errors.append(f"duration {duration}s outside expected range")

    # 7) Audio sync: audio duration ≈ video duration.
    audio_sync_ok = True
    if video_stream and audio_stream:
        # The format duration is the container duration; we compare audio vs
        # video stream durations (if available).
        v_dur = float(video_stream.get("duration", duration) or duration)
        a_dur = float(audio_stream.get("duration", duration) or duration)
        audio_sync_ok = abs(v_dur - a_dur) < 1.0  # within 1 second
    checks.append(_qc("audio_sync", "ffprobe", "video≈audio", "<1s drift", audio_sync_ok))
    if not audio_sync_ok:
        technical_errors.append("audio/video duration drift > 1s")

    # 8) Black frames.
    black_ranges = _detect_black_frames(file_path)
    black_ok = black_ranges is not None and len(black_ranges) == 0
    black_measured = len(black_ranges) if black_ranges is not None else "detector_error"
    checks.append(_qc("black_frames", "ffmpeg", black_measured, 0, black_ok, f"{black_measured} black range(s)"))
    if black_ranges is None:
        technical_errors.append("black-frame detector failed")
    elif not black_ok:
        technical_errors.append(f"{len(black_ranges)} black-frame range(s) detected")

    # 9) Freeze frames.
    freeze_ranges = _detect_freeze_frames(file_path)
    freeze_ok = freeze_ranges is not None and len(freeze_ranges) == 0
    freeze_measured = len(freeze_ranges) if freeze_ranges is not None else "detector_error"
    checks.append(_qc("freeze_frames", "ffmpeg", freeze_measured, 0, freeze_ok, f"{freeze_measured} freeze range(s)"))
    if freeze_ranges is None:
        technical_errors.append("freeze-frame detector failed")
    elif not freeze_ok:
        technical_errors.append(f"{len(freeze_ranges)} freeze-frame range(s) detected")

    # 10) Render completion — first/middle/last frames non-black.
    if duration > 0:
        first_ok = _sample_frame_nonblack(file_path, 0.1)
        mid_ok = _sample_frame_nonblack(file_path, duration / 2.0)
        last_ok = _sample_frame_nonblack(file_path, max(0.1, duration - 0.1))
        render_complete = first_ok and mid_ok and last_ok
        checks.append(_qc("render_complete", "ffmpeg", f"first={first_ok},mid={mid_ok},last={last_ok}", "all non-black", render_complete))
        if not render_complete:
            technical_errors.append("render incomplete (first/middle/last frames not all non-black)")
    else:
        checks.append(_qc("render_complete", "ffmpeg", "skipped (duration=0)", "all non-black", False, "duration 0; cannot sample"))
        technical_errors.append("render_complete: skipped (duration 0)")

    # 11) Loudness + true peak.
    loudness = measure_loudness(file_path)
    lufs = loudness.lufs
    true_peak = loudness.true_peak_dbtp
    lufs_ok = loudness.silent if expect_silent else lufs is not None
    if expect_silent:
        detail = "silent video approved by the owner (WARN: no sound)" if lufs_ok else "sound found in a video approved as silent"
        checks.append(_qc("loudness_lufs", "pyloudnorm", lufs, "silent", lufs_ok, detail))
    else:
        checks.append(_qc("loudness_lufs", "pyloudnorm", lufs, "measurable", lufs_ok, f"LUFS={lufs}"))
        checks.append(_qc("true_peak_dbtp", "pyloudnorm", true_peak, "measurable", true_peak is not None, f"dBTP={true_peak}"))
    if lufs is not None and loudness_target_preset and not expect_silent:
        within, status = loudness_within_target(lufs, loudness_target_preset)
        checks.append(_qc("loudness_within_target", "pyloudnorm", lufs, loudness_target_preset, within, status))
        if status == "FAIL":
            technical_errors.append(f"loudness {lufs} LUFS outside {loudness_target_preset} target")
        elif status == "WARN":
            technical_errors.append(f"loudness {lufs} LUFS: WARN (within 2 LUFS of target)")
    if not lufs_ok:
        technical_errors.append(
            "sound found in a video approved as silent" if expect_silent
            else "the render has no audible sound" if loudness.silent
            else f"loudness measurement failed: {loudness.error}"
        )

    # 12) Corrupt-file decode test.
    decode_ok = _decode_test(file_path)
    checks.append(_qc("corrupt_file", "ffmpeg", decode_ok, True, decode_ok, "full decode test"))
    if not decode_ok:
        technical_errors.append("corrupt file: ffmpeg decode test failed")

    # 13) SHA-256 checksum.
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    sha = h.hexdigest()
    checks.append(_qc("checksum_sha256", "sha256", sha, "computed", True, f"sha256={sha[:16]}…"))

    # Final QC status.
    failed = [c for c in checks if not c["passed"]]
    hard_fail_checks = {
        "file_exists", "ffprobe_readable", "resolution", "frame_rate",
        "aspect_ratio", "duration", "audio_sync", "render_complete",
        "corrupt_file", "loudness_lufs", "true_peak_dbtp",
    }
    # A loudness target explicitly classified FAIL by the audio engine is
    # also a hard failure; WARN remains a warning.
    loudness_target_failed = any(
        c["name"] == "loudness_within_target" and c.get("detail") == "FAIL"
        for c in checks
    )
    has_hard_fail = loudness_target_failed or any(
        c["name"] in hard_fail_checks and not c["passed"] for c in checks
    )
    has_warn = bool(failed) or any("WARN" in (c.get("detail") or "") for c in checks)
    if has_hard_fail:
        qc_status = "FAIL"
        delivery_readiness = "NOT_READY"
    elif has_warn:
        qc_status = "PASS_WITH_WARNINGS"
        delivery_readiness = "READY"
    else:
        qc_status = "PASS"
        delivery_readiness = "READY"

    return {
        "qc_report": checks,
        "qc_status": qc_status,
        "technical_errors": technical_errors,
        "delivery_readiness": delivery_readiness,
        "render_metadata": {
            "file_path": file_path,
            "duration_seconds": duration,
            "width": width,
            "height": height,
            "fps": fps,
            "codec": video_stream.get("codec_name", "") if video_stream else "",
            "sha256": sha,
            "size": os.path.getsize(file_path),
            "loudness_lufs": lufs,
            "true_peak_dbtp": true_peak,
        },
    }
