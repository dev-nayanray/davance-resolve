"""Previews the owner sees before a decision: frames, audio, video, thumbnails.

Files are served through short-lived signed links, so a <video> or <img> tag
works without the login token and a link cannot be changed to reach another
file. Only files inside the project's own folder are signed, and only media
types. Generated frames are cached in 06_AI_Assets/previews; originals are
only read.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import subprocess
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from loguru import logger
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import AgentOutput, Project, ProjectAsset, Render, RenderStatus

MEDIA_TYPES = {
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
}
LINK_SECONDS = 3600
PREVIEW_FOLDER = os.path.join("06_AI_Assets", "previews")


def _key() -> bytes:
    return hashlib.sha256(b"media-preview:" + get_settings().JWT_SECRET.encode()).digest()


def _signature(path: str, expires: int) -> str:
    return hmac.new(_key(), f"{path}\n{expires}".encode(), hashlib.sha256).hexdigest()


def sign(path: str, seconds: int = LINK_SECONDS) -> str:
    """A link to `path` valid for `seconds`. The caller checks the file is allowed."""
    expires = int(time.time()) + seconds
    encoded = base64.urlsafe_b64encode(path.encode()).decode()
    return "/media/preview?" + urlencode({"p": encoded, "e": expires, "s": _signature(path, expires)})


def verify(encoded: str, expires: int, signature: str) -> Optional[str]:
    """The signed path, or None when the link was changed or has expired."""
    try:
        path = base64.urlsafe_b64decode(encoded.encode()).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    if expires < time.time() or not hmac.compare_digest(_signature(path, expires), signature):
        return None
    return path


def _inside(path: str, root: str) -> bool:
    try:
        real, base = os.path.realpath(path), os.path.realpath(root)
        return os.path.commonpath([real, base]) == base
    except ValueError:  # different drives on Windows
        return False


def allowed(path: Optional[str], project: Project) -> bool:
    return bool(
        path and project.root_path and os.path.splitext(path)[1].lower() in MEDIA_TYPES
        and _inside(path, project.root_path) and os.path.isfile(path)
    )


def _ffmpeg_frame(source: str, seconds: float, target: str, video_filter: str = "") -> Optional[str]:
    if os.path.isfile(target):
        return target
    os.makedirs(os.path.dirname(target), exist_ok=True)
    chain = ",".join(f for f in (video_filter, "scale=480:-2") if f)
    command = ["ffmpeg", "-v", "error", "-y", "-ss", f"{max(seconds, 0):.3f}", "-i", source, "-frames:v", "1", "-vf", chain, target]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning(f"preview frame failed for {source}: {exc!r}")
        return None
    return target if os.path.isfile(target) else None


def _per_channel(value: Any, default: float) -> List[float]:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return [float(v) for v in value]
    return [float(default if value is None else value)] * 3


def _cdl_filter(cdl: Dict[str, Any]) -> str:
    """ASC CDL slope/offset/power (one number or one per channel) and saturation, approximated with FFmpeg."""
    slope, offset, power = (_per_channel(cdl.get(k), d) for k, d in (("slope", 1.0), ("offset", 0.0), ("power", 1.0)))
    channels = [f"clip(pow(clip((val/255)*{slope[i]:.4f}+{offset[i]:.4f}\\,0\\,1)\\,{power[i]:.4f})*255\\,0\\,255)"
                for i in range(3)]
    saturation = float(cdl.get("saturation", 1.0))
    return f"lutrgb=r='{channels[0]}':g='{channels[1]}':b='{channels[2]}',hue=s={saturation:.3f}"


def _slope_text(cdl: Dict[str, Any]) -> str:
    slope = _per_channel(cdl.get("slope"), 1.0)
    return f"slope {slope[0]:.2f}" if len(set(slope)) == 1 else "slope " + " / ".join(f"{v:.2f}" for v in slope)


class _Builder:
    def __init__(self, db: Session, project: Project):
        self.db, self.project = db, project
        self.items: List[Dict[str, Any]] = []
        self.cache = os.path.join(project.root_path or "", PREVIEW_FOLDER)
        self._assets: Optional[Dict[str, str]] = None

    def add(self, kind: str, path: Optional[str], label: str, caption: str = "", group: str = "") -> None:
        if allowed(path, self.project):
            self.items.append({"kind": kind, "url": sign(path), "label": label, "caption": caption, "group": group})

    def asset(self, sha256: Optional[str]) -> Optional[str]:
        if self._assets is None:
            rows = self.db.query(ProjectAsset.sha256, ProjectAsset.file_path).filter(ProjectAsset.project_id == self.project.id)
            self._assets = {sha: path for sha, path in rows if sha}
        return self._assets.get(sha256 or "")

    def frame(self, source: Optional[str], seconds: float, tag: str, video_filter: str = "") -> Optional[str]:
        if not allowed(source, self.project):
            return None
        name = hashlib.sha256(f"{source}|{seconds:.3f}|{video_filter}".encode()).hexdigest()[:20]
        return _ffmpeg_frame(source, seconds, os.path.join(self.cache, f"{tag}_{name}.jpg"), video_filter)

    def latest_output(self, agent_id: str) -> Dict[str, Any]:
        row = (
            self.db.query(AgentOutput).filter(AgentOutput.project_id == self.project.id, AgentOutput.agent_id == agent_id)
            .order_by(AgentOutput.id.desc()).first()
        )
        return (row.output_json or {}) if row else {}


def build_previews(db: Session, project: Project, approval_type: str, result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Media the owner should look at for one decision. Never raises."""
    if not project.root_path:
        return []
    b = _Builder(db, project)
    try:
        if approval_type == "editing_plan":
            for shot in result.get("shots") or []:
                start, end = float(shot.get("in_point_seconds") or 0), float(shot.get("out_point_seconds") or 0)
                caption = f"{shot.get('role') or 'shot'} · {start:.1f}–{end:.1f} s"
                b.add("image", b.frame(b.asset(shot.get("source_file_id")), (start + end) / 2, "shot"), shot.get("shot_id") or "shot", caption)
        elif approval_type == "color_grade":
            for i, cdl in enumerate((result.get("color_correction_plan") or {}).get("cdl") or [], start=1):
                source = b.asset(cdl.get("shot_ref"))
                b.add("image", b.frame(source, 1.0, "before"), f"Shot {i} before", "original", f"shot-{i}")
                b.add("image", b.frame(source, 1.0, "after", _cdl_filter(cdl)), f"Shot {i} after",
                      f"{_slope_text(cdl)} · approximate preview; the final grade is made in Resolve", f"shot-{i}")
        elif approval_type == "audio_mix":
            # The finished mix of each cut first: what the owner is approving.
            for kind, mix in (result.get("mixes") or {}).items():
                if not isinstance(mix, dict):
                    continue
                lufs = mix.get("lufs")
                music = (mix.get("music") or {}).get("file")
                caption = " · ".join(x for x in (
                    f"{lufs:.1f} LUFS" if isinstance(lufs, (int, float)) else "",
                    f"music {music}" if music else "no music",
                    "within target" if mix.get("within_target") else "check the level",
                ) if x)
                b.add("audio", mix.get("mix_path"), f"{kind} mix", caption, "mix")
            for item in (result.get("audio_editing_plan") or {}).get("processed_audio_files") or []:
                measured = item.get("measured_lufs")
                caption = f"{measured:.1f} LUFS after cleaning" if isinstance(measured, (int, float)) else ""
                b.add("audio", item.get("processed_path"), os.path.basename(str(item.get("source_path") or "audio")), caption)
        elif approval_type == "final_render":
            from app.render.dispatcher import main_renders, render_kind

            render = (
                main_renders(db.query(Render).filter(Render.project_id == project.id)).order_by(Render.id.desc()).first()
            )
            if render:
                b.add("video", render.file_path, render.filename, f"{render.width}x{render.height} · {render.duration_seconds or 0:.1f} s")
                # Agent 4's highlight and short from the same render step: approved with the main edit.
                extras = (db.query(Render).filter(Render.project_id == project.id, Render.task_id == render.task_id,
                                                  Render.status == RenderStatus.COMPLETED).order_by(Render.id).all()
                          if render.task_id else [])
                for extra in extras:
                    kind = render_kind(extra)
                    if kind != "main":
                        b.add("video", extra.file_path, extra.filename,
                              f"{kind} · {extra.width}x{extra.height} · {extra.duration_seconds or 0:.1f} s")
        elif approval_type in ("package", "publish"):
            for thumb in b.latest_output("A09").get("thumbnails") or []:
                b.add("image", thumb.get("file_path"), f"Thumbnail {thumb.get('variation_id', '')}", thumb.get("concept") or "")
            packages = result.get("platform_packages") or []
            video = next((p.get("video_file_ref") for p in packages if p.get("video_file_ref")), None)
            b.add("video", video, os.path.basename(video or ""), "the file that will be delivered")
    except Exception as exc:  # noqa: BLE001 - a preview must never block a decision
        logger.warning(f"previews for {approval_type} failed: {exc!r}")
    return b.items
