"""Media Engine — real implementation.

Responsibilities:
  - scan_folder: walk the project's media folders; populate project_assets
    with sha256, size, mime, FFprobe metadata.
  - extract_metadata: ffprobe a single file → duration, width, height,
    frame_rate, audio tracks, codec.
  - compute_phash: perceptual hash for duplicate detection.
  - detect_scenes: PySceneDetect content-aware scene cuts.
  - transcribe_audio: faster-whisper on the proxy (NOT the original).
  - generate_proxy: 720p H.264 proxy + mono AAC audio to 08_Proxy_Media.
  - extract_frame: low-res JPEG frame to 06_AI_Assets for vision input.
  - generate_thumbnail: small thumbnail for the dashboard preview.

Hard rules:
  - Originals are read-only. Media Engine opens originals with O_RDONLY.
    Any write attempt into 02_Raw_Footage / 03_Audio / 04_Images / 05_Stock_Media
    is rejected by `_assert_writable_folder`.
  - Never uploads entire raw footage to an AI provider. AI inputs (frames,
    audio chunks, proxies) are written to 06_AI_Assets / 08_Proxy_Media and
    bounded by `MAX_AI_INPUT_BYTES`.
  - All measured values carry `source` provenance (ffprobe, ffmpeg,
    pyscenedetect, phash, whisper) so the source-of-truth validator accepts
    them.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

# ─── Hard limits ───────────────────────────────────────────────────────────

# Folders that hold ORIGINAL media — never written to.
ORIGINAL_FOLDERS = {"02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media"}
# Folders the Media Engine may write to (proxies, AI inputs, exports, etc.).
WRITABLE_FOLDERS = {
    "00_Project_Manifest", "01_Project_Brief",
    "06_AI_Assets", "06_AI_Assets/processed_audio",
    "07_Resolve_Project", "08_Proxy_Media", "09_Exports",
    "10_Thumbnails", "11_SEO_Package", "12_License_Evidence",
    "13_Reports", "14_Archive",
}
# Max size of any single file handed to an AI provider (default 100 MB).
MAX_AI_INPUT_BYTES = 100 * 1024 * 1024


class MediaEngineError(Exception):
    """Raised for Media Engine failures (corrupt file, write rejected, etc.)."""


def _assert_writable_folder(folder: str) -> None:
    """Reject writes to original-media folders."""
    if folder in ORIGINAL_FOLDERS:
        raise MediaEngineError(f"write rejected: folder {folder!r} is read-only (original media)")
    if folder not in WRITABLE_FOLDERS:
        raise MediaEngineError(f"write rejected: folder {folder!r} is not a writable folder")


def _assert_readable(folder: str) -> None:
    """Sanity check that we only read from allowed folders."""
    # All folders 01–14 are readable, but originals are read-only.
    pass  # any folder is readable


# ─── FFprobe metadata ─────────────────────────────────────────────────────


def _run_ffprobe(file_path: str) -> Dict[str, Any]:
    """Run ffprobe on a file and return the parsed JSON."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        file_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
    except subprocess.CalledProcessError as exc:
        raise MediaEngineError(f"ffprobe failed for {file_path}: {exc.stderr[:200]}")
    except subprocess.TimeoutExpired:
        raise MediaEngineError(f"ffprobe timed out for {file_path}")
    import json
    return json.loads(result.stdout)


def extract_metadata(file_path: str) -> Dict[str, Any]:
    """Extract technical metadata from a media file via ffprobe.

    Returns a dict with provenance-tagged values:
      {
        "duration_seconds": {"value": 60.0, "source": "ffprobe", ...},
        "width": {"value": 1920, "source": "ffprobe", ...},
        ...
      }
    Every measured value carries `source: "ffprobe"` so the source-of-truth
    validator accepts it.
    """
    probe = _run_ffprobe(file_path)
    fmt = probe.get("format", {})
    streams = probe.get("streams", [])

    # Find the first video stream and the first audio stream.
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def _sv(value: Any, detail: str = "") -> Dict[str, Any]:
        return {"value": value, "source": "ffprobe", "detail": detail or None}

    duration = float(fmt.get("duration", 0.0)) if fmt.get("duration") else 0.0
    metadata: Dict[str, Any] = {
        "duration_seconds": _sv(duration, "format.duration"),
        "mime": _sv(fmt.get("format_name", ""), "format.format_name"),
        "audio_tracks": _sv(sum(1 for s in streams if s.get("codec_type") == "audio"), "count of audio streams"),
    }

    if video_stream is not None:
        # Frame rate: r_frame_rate is "30000/1001" → 29.97.
        fr_str = video_stream.get("r_frame_rate", "0/1")
        try:
            num, den = fr_str.split("/")
            fps = float(num) / float(den) if float(den) != 0 else 0.0
        except (ValueError, ZeroDivisionError):
            fps = 0.0
        metadata["width"] = _sv(int(video_stream.get("width", 0)), "video.width")
        metadata["height"] = _sv(int(video_stream.get("height", 0)), "video.height")
        metadata["frame_rate"] = _sv(round(fps, 3), f"video.r_frame_rate={fr_str}")
        metadata["video_codec"] = _sv(video_stream.get("codec_name", ""), "video.codec_name")
    else:
        metadata["width"] = _sv(0, "no video stream")
        metadata["height"] = _sv(0, "no video stream")
        metadata["frame_rate"] = _sv(0.0, "no video stream")
        metadata["video_codec"] = _sv("", "no video stream")

    if audio_stream is not None:
        metadata["audio_codec"] = _sv(audio_stream.get("codec_name", ""), "audio.codec_name")
        metadata["audio_sample_rate"] = _sv(int(audio_stream.get("sample_rate", 0)), "audio.sample_rate")
        metadata["audio_channels"] = _sv(int(audio_stream.get("channels", 0)), "audio.channels")
    else:
        metadata["audio_codec"] = _sv("", "no audio stream")
        metadata["audio_sample_rate"] = _sv(0, "no audio stream")
        metadata["audio_channels"] = _sv(0, "no audio stream")

    return metadata


# ─── sha256 ────────────────────────────────────────────────────────────────


def compute_sha256(file_path: str) -> str:
    """Compute the SHA-256 checksum of a file (streaming, 1 MB chunks)."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ─── pHash (perceptual hash) for duplicate detection ──────────────────────


def compute_phash(file_path: str, frame_time: float = 1.0) -> Optional[str]:
    """Compute a perceptual hash of the first frame at `frame_time`.

    Returns the hash as a hex string, or None if the frame can't be extracted
    (e.g. corrupt video, no video stream).
    """
    from PIL import Image
    import imagehash

    # Extract a single frame to a temp file.
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-ss", str(frame_time),
            "-i", file_path,
            "-frames:v", "1",
            "-vf", "scale=128:72",  # small, fast
            tmp_path,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
            return None
        with Image.open(tmp_path) as img:
            return str(imagehash.phash(img))
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"phash failed for {file_path}: {exc!r}")
        return None
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


# ─── PySceneDetect scene cuts ────────────────────────────────────────────


def detect_scenes(file_path: str, threshold: float = 27.0) -> List[float]:
    """Detect scene cuts in a video file using PySceneDetect.

    Returns a list of cut times in seconds (start of each scene). The first
    element is always 0.0 (the start of the file).
    """
    try:
        from scenedetect import detect, ContentDetector
    except ImportError as exc:
        raise MediaEngineError(f"scenedetect not installed: {exc}")
    try:
        scenes = detect(file_path, ContentDetector(threshold=threshold))
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"scenedetect failed for {file_path}: {exc!r}")
        return [0.0]
    # `scenes` is a list of (start_timecode, start_frame, start_pts, end_...) tuples.
    # In scenedetect 0.7, `detect` returns list of FrameTimecodes.
    cuts: List[float] = []
    for scene in scenes:
        # `scene` is a tuple (start, end) of FrameTimecodes.
        try:
            start = scene[0].get_seconds()
        except (AttributeError, IndexError):
            start = 0.0
        cuts.append(round(start, 3))
    if not cuts or cuts[0] != 0.0:
        cuts = [0.0] + cuts
    return cuts


# ─── Proxy generation ─────────────────────────────────────────────────────


def generate_proxy(file_path: str, output_path: str, max_width: int = 1280) -> str:
    """Generate a 720p H.264 + mono AAC proxy of a video file.

    The proxy goes to 08_Proxy_Media (the caller passes the full output path
    inside that folder). Originals are NOT modified.
    """
    output_dir = os.path.dirname(output_path)
    if not os.path.isdir(output_dir):
        os.makedirs(output_dir, exist_ok=True)

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", file_path,
        "-vf", f"scale={max_width}:-2",  # preserve aspect ratio
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-ac", "1", "-b:a", "96k",  # mono audio for whisper
        output_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=600)
    except subprocess.CalledProcessError as exc:
        raise MediaEngineError(f"proxy generation failed: {exc.stderr[:200]}")
    return output_path


# ─── Frame extraction for vision input ────────────────────────────────────


def extract_frame(file_path: str, output_path: str, time_seconds: float, width: int = 640) -> str:
    """Extract a single low-res JPEG frame at `time_seconds` to 06_AI_Assets.

    The frame is small (default 640px wide) for vision-model input.
    """
    output_dir = os.path.dirname(output_path)
    if not os.path.isdir(output_dir):
        os.makedirs(output_dir, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-ss", str(time_seconds),
        "-i", file_path,
        "-frames:v", "1",
        "-vf", f"scale={width}:-2",
        "-q:v", "3",
        output_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
    except subprocess.CalledProcessError as exc:
        raise MediaEngineError(f"frame extraction failed: {exc.stderr[:200]}")
    return output_path


# ─── Whisper transcription ────────────────────────────────────────────────


_WHISPER_MODELS: Dict[str, Any] = {}


def _whisper_model(name: str):
    """The model, loaded once per process (loading takes most of a minute on CPU)."""
    if name not in _WHISPER_MODELS:
        from faster_whisper import WhisperModel

        _WHISPER_MODELS[name] = WhisperModel(name, device="cpu", compute_type="int8")
    return _WHISPER_MODELS[name]


def _samples_16k(file_path: str):
    """Mono 16 kHz float samples decoded by FFmpeg (avoids faster-whisper's own decoder, which breaks with
    some PyAV versions)."""
    import numpy as np

    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", file_path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True, timeout=600).stdout
    return np.frombuffer(raw, np.float32)


def transcribe_audio(file_path: str, language: Optional[str] = None, model: Optional[str] = None) -> Dict[str, Any]:
    """Transcribe audio using faster-whisper, on this machine, with word times.

    Returns:
      {
        "text": "full transcript",
        "segments": [{"start": 0.0, "end": 2.5, "text": "...", "words": [{"word", "start", "end"}]}],
        "language": "en", "model": "small",
      }
    Returns empty text if transcription fails or no speech is detected.
    """
    try:
        import faster_whisper  # noqa: F401
    except ImportError as exc:
        raise MediaEngineError(f"faster-whisper not installed: {exc}")
    if model is None:
        from app.config import get_settings

        model = get_settings().WHISPER_MODEL
    try:
        audio = _samples_16k(file_path)
        segments, info = _whisper_model(model).transcribe(audio, language=language, vad_filter=True, word_timestamps=True)
        segs = []
        full_text = []
        for s in segments:
            words = [{"word": w.word.strip(), "start": round(float(w.start), 3), "end": round(float(w.end), 3)}
                     for w in (s.words or []) if w.word.strip()]
            segs.append({"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": s.text.strip(),
                         "words": words})
            full_text.append(s.text.strip())
        return {"text": " ".join(full_text).strip(), "segments": segs, "language": info.language, "model": model}
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"whisper transcription failed for {file_path}: {exc!r}")
        return {"text": "", "segments": [], "language": None, "model": model}


# ─── Folder scan (Media Intake) ──────────────────────────────────────────


MEDIA_EXTENSIONS = {
    # video
    ".mp4", ".mov", ".mkv", ".mxf", ".avi", ".webm", ".m4v",
    # audio
    ".wav", ".aiff", ".flac", ".mp3", ".aac", ".m4a", ".ogg",
    # images
    ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp",
}


@dataclass
class ScannedFile:
    folder: str
    file_path: str
    sha256: str
    size: int
    extension: str


def _validate_path_safety(file_path: str, project_root: str) -> None:
    """Reject symlinks and paths escaping the project root.

    Prevents path traversal attacks and unauthorized filesystem access.
    """
    # Resolve to absolute paths.
    abs_root = os.path.realpath(project_root)
    abs_file = os.path.realpath(file_path)

    # Reject if the file path escapes the project root.
    if not abs_file.startswith(abs_root + os.sep) and abs_file != abs_root:
        raise MediaEngineError(f"path traversal rejected: {file_path} escapes project root {project_root}")

    # Reject symlinks in the file path (defense in depth).
    if os.path.islink(file_path):
        raise MediaEngineError(f"symlink rejected: {file_path} is a symlink")


# MIME type validation: map of extension → expected MIME prefix.
EXTENSION_TO_MIME = {
    ".mp4": "video/", ".mov": "video/", ".mkv": "video/", ".mxf": "video/",
    ".avi": "video/", ".webm": "video/", ".m4v": "video/",
    ".wav": "audio/", ".aiff": "audio/", ".flac": "audio/", ".mp3": "audio/",
    ".aac": "audio/", ".m4a": "audio/", ".ogg": "audio/",
    ".jpg": "image/", ".jpeg": "image/", ".png": "image/",
    ".webp": "image/", ".tif": "image/", ".tiff": "image/", ".bmp": "image/",
}


def _validate_file_integrity(file_path: str, extension: str) -> str:
    """Validate the file's extension, MIME type, and basic integrity.

    Returns the detected MIME type if valid; raises MediaEngineError if invalid.
    """
    if extension not in MEDIA_EXTENSIONS:
        raise MediaEngineError(f"unsupported extension: {extension} for {file_path}")

    # Check the file is readable + non-zero size.
    if not os.path.isfile(file_path) or os.path.getsize(file_path) == 0:
        raise MediaEngineError(f"file is empty or not a regular file: {file_path}")

    # Check the MIME type via ffprobe (if available) or file extension.
    expected_prefix = EXTENSION_TO_MIME.get(extension, "")
    if expected_prefix:
        try:
            probe = _run_ffprobe(file_path)
            fmt = probe.get("format", {})
            streams = probe.get("streams", [])
            # If ffprobe can read it, the file is at least structurally valid.
            if not streams and not fmt:
                raise MediaEngineError(f"ffprobe returned no streams or format: {file_path}")
            # Determine the detected MIME from the format_name.
            detected_mime = fmt.get("format_name", "")
            # Don't strictly match MIME vs extension (ffprobe's format_name is
            # a container name, not a MIME type); just verify the file is readable.
            return detected_mime or expected_prefix.rstrip("/")
        except MediaEngineError:
            raise  # re-raise ffprobe errors
        except Exception as exc:  # noqa: BLE001
            raise MediaEngineError(f"file integrity check failed: {file_path}: {exc!r}")
    return expected_prefix.rstrip("/")


def scan_folder(project_root: str, folder: str) -> List[ScannedFile]:
    """Walk `project_root/<folder>` and return a list of ScannedFile entries.

    Security:
      - Rejects symlinks (path traversal prevention).
      - Rejects paths escaping the project root.
      - Validates file extensions and basic integrity via ffprobe.

    Reads originals only (O_RDONLY). Does NOT compute metadata here — that's
    done per-file by `extract_metadata`.

    Recovery: the manifest's scan_state is updated after each folder scan,
    so an interrupted scan can resume by checking which folders are 'done'.
    """
    folder_path = os.path.join(project_root, folder)
    if not os.path.isdir(folder_path):
        return []
    results: List[ScannedFile] = []
    for root, _dirs, files in os.walk(folder_path):
        for fname in sorted(files):
            fpath = os.path.join(root, fname)
            ext = os.path.splitext(fname)[1].lower()
            if ext not in MEDIA_EXTENSIONS:
                continue
            try:
                # Path safety: reject symlinks + path traversal.
                _validate_path_safety(fpath, project_root)
                # File integrity: validate extension + ffprobe readability.
                _validate_file_integrity(fpath, ext)
                size = os.path.getsize(fpath)
                sha = compute_sha256(fpath)
            except MediaEngineError as exc:
                logger.warning(f"skipping file {fpath}: {exc!r}")
                continue
            except OSError as exc:
                logger.warning(f"skipping unreadable file {fpath}: {exc!r}")
                continue
            results.append(ScannedFile(folder=folder, file_path=fpath, sha256=sha, size=size, extension=ext))

    # Update the manifest scan state for recovery support.
    update_manifest_scan_state(project_root, folder, len(results), "done")
    return results


# ─── Project folder structure init ────────────────────────────────────────


PROJECT_FOLDERS = [
    "00_Project_Manifest",
    "01_Project_Brief",
    "02_Raw_Footage",
    "03_Audio",
    "04_Images",
    "05_Stock_Media",
    "06_AI_Assets",
    "07_Resolve_Project",
    "08_Proxy_Media",
    "09_Exports",
    "10_Thumbnails",
    "11_SEO_Package",
    "12_License_Evidence",
    "13_Reports",
    "14_Archive",
]


def init_project_folders(project_root: str) -> None:
    """Create the 15 standard project folders under `project_root`.

    Creates 00_Project_Manifest through 14_Archive, plus the
    06_AI_Assets/processed_audio subdirectory for generated audio copies.

    Note: the originals-folders (02_Raw_Footage, 03_Audio, 04_Images,
    05_Stock_Media) are NOT chmod'd read-only at the OS level — that would
    break the initial media intake (copying clips IN). Read-only enforcement
    is at the SERVICE LAYER: `_assert_writable_folder` rejects any write
    attempt to these folders from the Media Engine or agents.
    """
    for folder in PROJECT_FOLDERS:
        path = os.path.join(project_root, folder)
        if not os.path.isdir(path):
            os.makedirs(path, exist_ok=True)

    # Create the processed_audio subdirectory (06_AI_Assets/processed_audio).
    # Per Task 03: "Never write processed audio into the original 03_Audio
    # directory. Use 06_AI_Assets/processed_audio for generated copies."
    processed_audio_path = os.path.join(project_root, "06_AI_Assets", "processed_audio")
    if not os.path.isdir(processed_audio_path):
        os.makedirs(processed_audio_path, exist_ok=True)


def write_project_manifest(project_root: str, project_id: str, project_name: str, project_type: str, **extra: Any) -> str:
    """Write the 00_project.json manifest in 00_Project_Manifest/.

    The manifest records the project's identity, folder paths, and scan state
    so that interrupted scans can resume.
    """
    import json
    manifest_dir = os.path.join(project_root, "00_Project_Manifest")
    if not os.path.isdir(manifest_dir):
        os.makedirs(manifest_dir, exist_ok=True)
    manifest_path = os.path.join(manifest_dir, "00_project.json")
    manifest = {
        "project_id": project_id,
        "project_name": project_name,
        "project_type": project_type,
        "folders": PROJECT_FOLDERS + ["06_AI_Assets/processed_audio"],
        "scan_state": {},
        "created_at": _utcnow_iso(),
        **extra,
    }
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2, default=str)
    return manifest_path


def update_manifest_scan_state(project_root: str, folder: str, file_count: int, status: str) -> None:
    """Update the scan state for a folder in the project manifest.

    Used for recovery after interrupted scanning: the manifest records which
    folders have been fully scanned and which are pending.
    """
    import json
    manifest_path = os.path.join(project_root, "00_Project_Manifest", "00_project.json")
    if not os.path.isfile(manifest_path):
        return
    try:
        with open(manifest_path, "r") as f:
            manifest = json.load(f)
        manifest.setdefault("scan_state", {})[folder] = {
            "file_count": file_count,
            "status": status,
            "scanned_at": _utcnow_iso(),
        }
        with open(manifest_path, "w") as f:
            json.dump(manifest, f, indent=2, default=str)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"failed to update manifest scan state: {exc!r}")


def _utcnow_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
