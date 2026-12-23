"""Mock renderer — produces a real rendered file with ffmpeg for dev/test.

The real renderer runs on the editing workstation via the Resolve Controller
(`render_add_job` + `render_start` + `render_status`). On the dev sandbox
(no Resolve), this mock renderer produces an actual .mp4/.mov file using
ffmpeg so the post-render QC has a real file to validate.

The mock renderer is triggered by setting `LLM_PROVIDER=mock` (or any dev
env) — the dispatcher checks `APP_ENV != 'production'` and uses the mock
renderer instead of enqueuing a command to the controller.

The mock renderer:
  1. Takes the approved shots (or one source clip for a manual test render).
  2. Joins them in order at the preset's resolution + codec + container,
     using the cleaned audio where the audio plan produced it.
  3. Writes the file to `09_Exports/<project-slug>/<filename>`.
  4. Returns the file path + the FFprobe metadata for the renders table.

For the zero-frame HEVC test, the mock renderer can be told to produce a
"corrupt" render (a 1-frame all-black file) to exercise the post-render QC
zero-frame detection.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger

from app.render.presets import RenderPreset, get_preset


@dataclass
class MockRenderResult:
    """The result of a mock render."""

    file_path: str
    filename: str
    sha256: str
    size: int
    duration_seconds: float
    width: int
    height: int
    fps: float
    codec: str
    error: Optional[str] = None


def _ffprobe_rendered(file_path: str) -> Dict[str, Any]:
    """Run ffprobe on the rendered file and return parsed metadata."""
    from app.media.engine import _run_ffprobe
    return _run_ffprobe(file_path)


@dataclass
class Segment:
    """One planned shot. `end=None` means the whole clip."""

    path: str
    start: float = 0.0
    end: Optional[float] = None
    audio_path: Optional[str] = None  # cleaned audio, same timing as `path`


RENDER_TIMEOUT_SECONDS = 60 * 60


def _thread_limits(args: List[str]) -> List[str]:
    """Apply FFMPEG_THREADS (0 = unchanged): a global filter limit first, the encoder limit before the output file."""
    from app.config import get_settings

    threads = max(0, int(get_settings().FFMPEG_THREADS or 0))
    if not threads or not args:
        return args
    return ["-filter_complex_threads", str(threads), *args[:-1], "-threads", str(threads), args[-1]]


def _run_ffmpeg(args: List[str]) -> None:
    subprocess.run(["ffmpeg", "-v", "error", *_thread_limits(args)], capture_output=True, text=True, check=True,
                   timeout=RENDER_TIMEOUT_SECONDS)


def _has_audio(path: str) -> bool:
    return any(s.get("codec_type") == "audio" for s in _ffprobe_rendered(path).get("streams", []))


def _audio_seconds(path: str) -> float:
    try:
        return float(_ffprobe_rendered(path).get("format", {}).get("duration") or 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def _segment_length(segment: Segment) -> float:
    if segment.end is not None:
        return max(0.0, segment.end - segment.start)
    return max(0.0, float(_ffprobe_rendered(segment.path).get("format", {}).get("duration") or 0.0) - segment.start)


MIX_LENGTH_TOLERANCE = 0.1
FADE_SECONDS = 0.4


def _overlay_chains(overlays: List[Dict[str, Any]], first_input: int, fps: float, total: float) -> tuple:
    """Inputs and filters laying full-frame PNG graphics over [video] at their times."""
    args: List[str] = []
    chains: List[str] = []
    current = "video"
    for n, item in enumerate(overlays):
        index = first_input + n
        start, end = float(item["start"]), min(float(item["end"]), total)
        if end <= start:
            continue
        if item.get("fade"):
            args += ["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{total:.3f}", "-i", item["png"]]
            fade = min(FADE_SECONDS, (end - start) / 3)
            chains.append(f"[{index}:v:0]format=rgba,fade=t=in:st={start:.3f}:d={fade:.3f}:alpha=1,"
                          f"fade=t=out:st={end - fade:.3f}:d={fade:.3f}:alpha=1[g{n}]")
        else:
            args += ["-i", item["png"]]
            chains.append(f"[{index}:v:0]format=rgba[g{n}]")
        chains.append(f"[{current}][g{n}]overlay=0:0:enable='between(t,{start:.3f},{end:.3f})'[o{n}]")
        current = f"o{n}"
    return args, chains, current


def _join_segments(segments: List[Segment], preset: RenderPreset, output_path: str, fill: bool = False,
                   mix_path: Optional[str] = None, overlays: Optional[List[Dict[str, Any]]] = None) -> None:
    """Join the shots in order and bring the mix to the preset's loudness.

    fill: crop the centre of each shot to fill the frame (the 9:16 short) instead of letterboxing it.
    mix_path: the finished sound of this cut (Agent 7); used when it is as long as the picture.
    overlays: graphics and subtitle cards (full-frame PNGs) with their times.
    """
    from app.media.audio import LOUDNESS_TARGETS, measure_loudness

    lengths = [_segment_length(s) for s in segments]
    if not segments or min(lengths) <= 0:
        raise RuntimeError("a planned shot has no duration")

    with tempfile.TemporaryDirectory(prefix="davance_mix_") as tmp:
        # Audio first: the gain must come from a measurement of the whole mix.
        total = sum(lengths)
        if mix_path and abs(_audio_seconds(mix_path) - total) <= MIX_LENGTH_TOLERANCE:
            _build_mix = False
        else:
            if mix_path:
                logger.warning(f"the finished mix is not as long as the picture ({total:.2f} s); using the clips' own sound")
            _build_mix = True
            mix_path = os.path.join(tmp, "mix.wav")
        args: List[str] = []
        if _build_mix:
            for segment, length in zip(segments, lengths):
                source = segment.audio_path or segment.path
                if _has_audio(source):
                    args += ["-ss", f"{segment.start:.3f}", "-t", f"{length:.3f}", "-i", source]
                else:
                    args += ["-f", "lavfi", "-t", f"{length:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            # apad + atrim keeps every shot's audio exactly as long as its picture.
            chains = [
                f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{length:.3f},asetpts=PTS-STARTPTS[a{i}]"
                for i, length in enumerate(lengths)
            ]
            joined = "".join(f"[a{i}]" for i in range(len(segments)))
            chains.append(f"{joined}concat=n={len(segments)}:v=0:a=1[mix]")
            _run_ffmpeg(["-y", *args, "-filter_complex", ";".join(chains), "-map", "[mix]", "-c:a", "pcm_s16le", mix_path])

        audio_filters: List[str] = []
        low, high = LOUDNESS_TARGETS.get(preset.name, (-16.0, -14.0))
        measured = measure_loudness(mix_path)
        if measured.lufs is not None:
            gain_db = (low + high) / 2.0 - measured.lufs
            audio_filters = ["-af", f"volume={gain_db:.2f}dB,alimiter=limit=0.84:level=disabled"]

        pixel_format = "yuv422p10le" if preset.video_codec == "prores" else "yuv420p"
        args = []
        for segment, length in zip(segments, lengths):
            args += ["-ss", f"{segment.start:.3f}", "-t", f"{length:.3f}", "-i", segment.path]
        frame = (
            f"scale={preset.width}:{preset.height}:force_original_aspect_ratio=increase,crop={preset.width}:{preset.height}"
            if fill else
            f"scale={preset.width}:{preset.height}:force_original_aspect_ratio=decrease,"
            f"pad={preset.width}:{preset.height}:(ow-iw)/2:(oh-ih)/2"
        )
        chains = [
            f"[{i}:v:0]{frame},setsar=1,fps={preset.fps},format={pixel_format},"
            f"setpts=PTS-STARTPTS[v{i}]"
            for i in range(len(segments))
        ]
        joined = "".join(f"[v{i}]" for i in range(len(segments)))
        chains.append(f"{joined}concat=n={len(segments)}:v=1:a=0[video]")
        extra, overlay_chains, picture = _overlay_chains(overlays or [], len(segments) + 1, preset.fps, total)
        chains += overlay_chains

        if preset.video_codec == "prores":
            video_codec = ["-c:v", "prores_ks", "-profile:v", "3"]  # ProRes 422 HQ
        else:
            video_codec = ["-c:v", "libx264", "-preset", "ultrafast", "-b:v", preset.video_bitrate or "10M"]
        audio_codec = ["-c:a", preset.audio_codec]
        if preset.audio_codec == "aac":
            audio_codec += ["-b:a", preset.audio_bitrate]
        _run_ffmpeg([
            "-n", *args, "-i", mix_path, *extra,
            "-filter_complex", ";".join(chains), "-map", f"[{picture}]", "-map", f"{len(segments)}:a:0", "-t", f"{total:.3f}",
            *video_codec, *audio_filters, *audio_codec, output_path,
        ])


def mock_render(
    source_clip_path: str,
    output_dir: str,
    filename: str,
    preset_name: str,
    produce_corrupt: bool = False,
    produce_zero_frames: bool = False,
    segments: Optional[List[Segment]] = None,
    fill: bool = False,
    mix_path: Optional[str] = None,
    overlays: Optional[List[Dict[str, Any]]] = None,
) -> MockRenderResult:
    """Render a file with ffmpeg (dev/test path).

    Args:
      source_clip_path: the clip to render when there is no shot list.
      output_dir: the 09_Exports/<project-slug>/ directory.
      filename: the versioned filename ({slug}_v{NN}_{preset}.mp4).
      preset_name: youtube_16x9 / shorts_9x16 / master.
      produce_corrupt: if True, write a non-video file (to test corrupt-file QC).
      produce_zero_frames: if True, produce a 1-frame all-black file
        (to test zero-frame detection — simulates the publicly-reported
        AddRenderJob HEVC bug).
      segments: the approved shots, in timeline order.

    Returns a MockRenderResult. Raises RuntimeError on ffmpeg failure.
    """
    preset = get_preset(preset_name)
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, filename)
    if os.path.exists(output_path):
        raise FileExistsError(f"refusing to overwrite existing render output: {output_path}")

    if produce_corrupt:
        # Write a non-video file (just bytes) to simulate a corrupt render.
        with open(output_path, "xb") as f:
            f.write(b"not a real video file")
        return MockRenderResult(
            file_path=output_path, filename=filename, sha256="", size=0,
            duration_seconds=0.0, width=0, height=0, fps=0.0, codec="",
            error="corrupt render (intentional)",
        )

    if produce_zero_frames:
        # Produce a 1-frame all-black file at the preset's resolution.
        # This simulates the AddRenderJob zero-frame HEVC bug.
        cmd = [
            "ffmpeg", "-n", "-v", "error",
            "-f", "lavfi", "-i", f"color=black:s={preset.width}x{preset.height}:r={preset.fps}:d=1",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration=1",
            "-frames:v", "1",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac",
            output_path,
        ]
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
    else:
        try:
            _join_segments(segments or [Segment(path=source_clip_path)], preset, output_path, fill=fill,
                           mix_path=mix_path if segments else None, overlays=overlays if segments else None)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f"ffmpeg render failed: {(exc.stderr or '').strip()[-400:]}") from exc

    # Probe the rendered file.
    try:
        probe = _ffprobe_rendered(output_path)
    except Exception as exc:  # noqa: BLE001
        return MockRenderResult(
            file_path=output_path, filename=filename, sha256="", size=0,
            duration_seconds=0.0, width=0, height=0, fps=0.0, codec="",
            error=f"ffprobe failed: {exc!r}",
        )

    fmt = probe.get("format", {})
    streams = probe.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    duration = float(fmt.get("duration", 0.0)) if fmt.get("duration") else 0.0

    # SHA-256 + size.
    import hashlib
    h = hashlib.sha256()
    size = 0
    with open(output_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    sha = h.hexdigest()

    width = int(video_stream.get("width", 0)) if video_stream else 0
    height = int(video_stream.get("height", 0)) if video_stream else 0
    fps = 0.0
    if video_stream:
        fr_str = video_stream.get("r_frame_rate", "0/1")
        try:
            num, den = fr_str.split("/")
            fps = float(num) / float(den) if float(den) != 0 else 0.0
        except (ValueError, ZeroDivisionError):
            fps = 0.0
    codec = video_stream.get("codec_name", "") if video_stream else ""

    return MockRenderResult(
        file_path=output_path,
        filename=filename,
        sha256=sha,
        size=size,
        duration_seconds=duration,
        width=width,
        height=height,
        fps=fps,
        codec=codec,
    )
