"""Real A02 agent: Agent 2 (camera and media metadata) at the media-scan step, Agent 3 (footage analysis) at the
footage-analysis step.

Both steps read every original file with FFprobe (duration, size, frame rate, audio), fingerprint it, find exact
duplicates from a perceptual hash and scene cuts with PySceneDetect. Then:

  * Media scan (Agent 2): the camera, its picture profile (log / HDR / Rec.709 / unknown, never guessed) and the
    technical facts (codec, bit depth, chroma, colour, timecode, date, rotation), and a small H.264 proxy per video
    in 08_Proxy_Media. Originals are only read.
  * Footage analysis (Agent 3): measured quality from frames sampled across each clip (`app.media.vision`):
    focus, exposure, black frames, shake, motion; near-duplicates over several frames; a verdict (keep / check /
    reject) with its reasons; and a best-shot score computed from those measures. It reads the proxy when there
    is one.

Every measured value carries its source so the source-of-truth validator accepts it. Nothing here calls an AI.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from loguru import logger

from app.agents.base import BaseAgent
from app.agents.schemas import A02Output
from app.config import get_settings
from app.media import camera, engine, speech, vision

PROXY_FOLDER = "08_Proxy_Media"


def proxy_name(sha256: str, file_path: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(os.path.basename(file_path))[0])[:60]
    return f"{sha256[:12]}_{stem}_proxy.mp4"


def make_proxy(file_path: str, sha256: str, proxy_dir: str) -> tuple[Optional[str], Optional[str]]:
    """The proxy for one video: reused when it exists, else made beside it and renamed into place. Returns (path, problem)."""
    target = os.path.join(proxy_dir, proxy_name(sha256, file_path))
    if os.path.isfile(target) and os.path.getsize(target) > 0:
        return target, None
    partial = target + ".part.mp4"
    try:
        engine.generate_proxy(file_path, partial)
        os.replace(partial, target)
        return target, None
    except (engine.MediaEngineError, OSError) as exc:
        if os.path.exists(partial):
            os.unlink(partial)
        return None, f"proxy not made for {os.path.basename(file_path)}: {exc}"


class A02Real(BaseAgent):
    AGENT_ID = "A02"
    OUTPUT_MODEL = A02Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        stage = input_data.get("stage_name") or "MEDIA_SCAN"
        files: List[Dict[str, Any]] = input_data.get("files", [])
        warnings: List[str] = []
        items: List[Dict[str, Any]] = []
        phashes_seen: Dict[str, str] = {}
        proxies: Dict[str, Optional[str]] = {}

        earlier = {m.get("sha256"): m for m in (input_data.get("media_scan") or {}).get("media_inventory", [])}
        proxy_dir = (input_data.get("folder_paths") or {}).get(PROXY_FOLDER)
        make_proxies = stage == "MEDIA_SCAN" and bool(proxy_dir) and get_settings().MEDIA_PROXIES_ENABLED

        for f in files:
            file_path = f.get("file_path", "")
            sha256 = f.get("sha256", "")
            if not file_path or not sha256:
                continue
            try:
                meta = engine.extract_metadata(file_path)
            except engine.MediaEngineError as exc:
                items.append(_corrupt(file_path, sha256, exc))
                warnings.append(f"{os.path.basename(file_path)} cannot be read: {exc}")
                continue

            phash = engine.compute_phash(file_path, frame_time=1.0)
            duplicate_of: Dict[str, Any] | None = None
            if phash is not None and phash in phashes_seen:
                duplicate_of = {"value": phashes_seen[phash], "source": "phash", "detail": f"matches phash {phash}"}
            elif phash is not None:
                phashes_seen[phash] = file_path

            is_video = meta.get("width", {}).get("value", 0) > 0
            scene_cuts: Dict[str, Any] | None = None
            if is_video:
                try:
                    scene_cuts = {"value": engine.detect_scenes(file_path), "source": "pyscenedetect", "detail": "ContentDetector"}
                except Exception as exc:  # noqa: BLE001
                    scene_cuts = {"value": [0.0], "source": "pyscenedetect", "detail": f"failed: {exc!r}"}

            item: Dict[str, Any] = {
                "file_path": file_path, "sha256": sha256,
                "duration_seconds": meta["duration_seconds"], "width": meta["width"], "height": meta["height"],
                "frame_rate": meta["frame_rate"], "audio_tracks": meta["audio_tracks"], "mime": meta["mime"],
                "duplicate_of": duplicate_of, "scene_cuts": scene_cuts, "best_shot_score": None,
            }

            if stage == "MEDIA_SCAN":
                item["camera"] = camera.describe_file(file_path)
                if make_proxies and is_video:
                    item["proxy_path"], problem = make_proxy(file_path, sha256, proxy_dir)
                    if problem:
                        warnings.append(problem)
            else:
                # Agent 3 only reads Agent 2's proxy; it does not list it as its own file.
                before = earlier.get(sha256) or {}
                item["camera"] = before.get("camera")
                proxies[sha256] = before.get("proxy_path")
            items.append(item)

        if stage == "FOOTAGE_ANALYSIS":
            warnings += _analyse_quality(items, proxies)

        recommended: List[Dict[str, Any]] = []
        for item in items:
            if (item.get("quality") or {}).get("verdict") == "reject":
                continue
            cuts = (item.get("scene_cuts") or {}).get("value") or [0.0]
            for i, start in enumerate(cuts):
                end = cuts[i + 1] if i + 1 < len(cuts) else (item["duration_seconds"]["value"] or 0.0)
                if end > start:
                    recommended.append({"label": f"{item['file_path'][-20:]}_scene{i+1}", "start": start, "end": end, "source_file": item["sha256"]})

        total = sum((it["duration_seconds"]["value"] or 0.0) for it in items)
        unique = sum(1 for it in items if it["duplicate_of"] is None)
        if unique != len(items):
            warnings.append(f"{len(items) - unique} duplicate(s) detected via pHash")
        summary = f"Analyzed {len(items)} media file(s): {unique} unique, {len(items) - unique} duplicate(s). Total duration: {total:.1f}s."
        if stage == "FOOTAGE_ANALYSIS":
            counts = {v: sum((it.get("quality") or {}).get("verdict") == v for it in items) for v in ("keep", "check", "reject")}
            summary += f" Shot check: {counts['keep']} keep, {counts['check']} to check, {counts['reject']} rejected."
        elif make_proxies:
            summary += f" Proxies: {sum(1 for it in items if it.get('proxy_path'))}."

        return {
            "agent_id": "A02", "schema_version": "0.1.0", "summary": summary, "warnings": warnings,
            "media_inventory": items, "footage_summary": summary, "recommended_editing_sections": recommended[:50],
        }


def _corrupt(file_path: str, sha256: str, exc: Exception) -> Dict[str, Any]:
    def bad(value: Any) -> Dict[str, Any]:
        return {"value": value, "source": "ffprobe", "detail": f"corrupt: {exc!s}"}

    return {
        "file_path": file_path, "sha256": sha256, "duration_seconds": bad(0), "width": bad(0), "height": bad(0),
        "frame_rate": bad(0.0), "audio_tracks": bad(0), "mime": bad(""), "duplicate_of": None, "scene_cuts": None,
        "best_shot_score": None,
        "quality": {"verdict": "reject", "score": 0.0, "reasons": ["the file cannot be read"], "parts": {}, "measures": None},
    }


def _analyse_quality(items: List[Dict[str, Any]], proxies: Dict[str, Optional[str]]) -> List[str]:
    """Agent 3: measure every readable video, then mark near-duplicates. Returns warnings."""
    warnings: List[str] = []
    clips: List[Dict[str, Any]] = []
    for item in items:
        if item.get("quality") or not (item["width"]["value"] or 0) > 0:
            continue
        duration = float(item["duration_seconds"]["value"] or 0.0)
        proxy = proxies.get(item["sha256"])
        source = proxy if proxy and os.path.isfile(proxy) else item["file_path"]
        try:
            measured = vision.analyse_clip(source, duration)
        except vision.VisionError as exc:
            item["quality"] = {"verdict": "reject", "score": 0.0, "reasons": [f"frames cannot be decoded: {exc}"], "parts": {}, "measures": None}
            item["best_shot_score"] = 0.0
            continue
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"quality analysis failed for {item['file_path']}: {exc!r}")
            warnings.append(f"quality not measured for {os.path.basename(item['file_path'])}: {exc}")
            continue
        quality = vision.verdict(measured, duration)
        hashes = measured.pop("hashes")
        quality["measures"] = {
            **measured, "source": vision.METHOD, "detail": f"{measured['samples']} points, frames at {vision.ANALYSIS_WIDTH} px",
            "read_from": "proxy" if source != item["file_path"] else "original",
        }
        quality["thresholds"] = dict(vision.THRESHOLDS)
        item["quality"] = quality
        # Speech in the original's sound (A-roll or B-roll for Agent 4); read only.
        item["speech"] = speech.detect(item["file_path"], has_audio=bool((item.get("audio_tracks") or {}).get("value")))
        clips.append({"key": item["sha256"], "name": os.path.basename(item["file_path"]), "hashes": hashes, "quality": quality,
                      "pixels": (item["width"]["value"] or 0) * (item["height"]["value"] or 0), "item": item})
    vision.mark_near_duplicates(clips)
    for clip in clips:
        item = clip["item"]
        item["near_duplicate_of"] = clip.get("near_duplicate_of")
        item["best_shot_score"] = item["quality"]["score"]
    for item in items:
        quality = item.get("quality") or {}
        if quality.get("verdict") == "reject":
            warnings.append(f"rejected {os.path.basename(item['file_path'])}: {'; '.join(quality.get('reasons', []))}")
    return warnings
