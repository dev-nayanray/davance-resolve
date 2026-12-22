"""A strict stand-in for DaVinci Resolve's scripting API, for tests only.

It offers only the methods named in Resolve's published scripting README
(Developer/Scripting/README.txt), with the argument shapes described there.
Anything else raises AttributeError or returns a failure, so code that calls an
invented method fails here instead of silently passing.

It is NOT Resolve. Its product name says "STAND-IN" so a report produced with
it can never be mistaken for a real workstation check.

Behaviour that the README does not pin down (marked "assumption" below) is the
part a real probe run on the workstation must confirm.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PRODUCT_NAME = "DaVinci Resolve Studio STAND-IN (not real Resolve)"
TIMELINE_START_FRAME_HOURS = 1  # Resolve timelines start at 01:00:00:00 by default

# Keys accepted by Project.SetRenderSettings in the README.
RENDER_SETTING_KEYS = {
    "SelectAllFrames", "MarkIn", "MarkOut", "TargetDir", "CustomName", "UniqueFilenameStyle",
    "ExportVideo", "ExportAudio", "FormatWidth", "FormatHeight", "FrameRate", "PixelAspectRatio",
    "VideoQuality", "AudioCodec", "AudioBitDepth", "AudioSampleRate", "ColorSpaceTag", "GammaTag",
    "ExportAlpha", "EncodingProfile", "MultiPassEncode", "AlphaMode", "NetworkOptimization",
}
RENDER_FORMATS = {"MP4": "mp4", "QuickTime": "mov"}
RENDER_CODECS = {
    "mp4": {"H.264": "H264", "H.265": "H265"},
    "mov": {"H.264": "H264", "Apple ProRes 422 HQ": "ProRes422HQ", "Apple ProRes 422": "ProRes422"},
}
FUSION_TITLES = {"Text+": 5.0, "Scroll": 5.0, "Background Reveal": 5.0}  # name -> default seconds
MARKER_COLORS = {"Blue", "Cyan", "Green", "Yellow", "Red", "Pink", "Purple", "Fuchsia", "Rose",
                 "Lavender", "Sky", "Mint", "Lemon", "Sand", "Cocoa", "Cream"}


class _Session:
    """Shared liveness: when Resolve is 'closed', every call returns None, like the real proxy."""

    def __init__(self) -> None:
        self.alive = True
        self.calls: List[str] = []


def _live(method):
    def wrapper(self, *args, **kwargs):
        session: _Session = self._session
        session.calls.append(f"{type(self).__name__}.{method.__name__}")
        if not session.alive:
            return None
        return method(self, *args, **kwargs)

    wrapper.__name__ = method.__name__
    return wrapper


def _probe_media(path: str) -> Dict[str, Any]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        capture_output=True, text=True, check=True,
    )
    data = json.loads(out.stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    duration = float(data.get("format", {}).get("duration") or 0)
    fps = 0.0
    if video:
        num, den = str(video.get("r_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    return {"duration": duration, "fps": fps, "has_video": video is not None, "has_audio": audio is not None,
            "width": int(video.get("width") or 0) if video else 0, "height": int(video.get("height") or 0) if video else 0}


def _timecode(frame: int, fps: float) -> str:
    rate = int(round(fps))
    f = frame % rate
    s = frame // rate
    return f"{s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}:{f:02d}"


def _frame_of(timecode: str, fps: float) -> Optional[int]:
    try:
        h, m, s, f = (int(p) for p in timecode.replace(";", ":").split(":"))
    except ValueError:
        return None
    rate = int(round(fps))
    return ((h * 60 + m) * 60 + s) * rate + f


def _triple(value: Any) -> Optional[List[float]]:
    try:
        parts = [float(p) for p in str(value).split()]
    except ValueError:
        return None
    return parts if len(parts) == 3 else None


class MediaPoolItem:
    def __init__(self, session: _Session, path: str):
        self._session = session
        self._path = path
        self._info = _probe_media(path)

    @_live
    def GetName(self):
        return os.path.basename(self._path)

    @_live
    def GetClipProperty(self, propertyName=None):
        fps = self._info["fps"] or 30.0
        props = {
            "File Path": self._path,
            "File Name": os.path.basename(self._path),
            "FPS": f"{fps:g}",
            "Frames": str(int(round(self._info["duration"] * fps))),
            "Type": "Video + Audio" if self._info["has_video"] and self._info["has_audio"]
            else "Video" if self._info["has_video"] else "Audio",
        }
        return props if propertyName is None else props.get(propertyName, "")

    @_live
    def GetMediaId(self):
        return str(abs(hash(self._path)))


class _FusionTool:
    def __init__(self):
        self.inputs = {"StyledText": "Custom Title"}

    def SetInput(self, name, value, *args):
        self.inputs[name] = value
        return True

    def GetInput(self, name, *args):
        return self.inputs.get(name)


class _FusionComp:
    def __init__(self):
        self._tool = _FusionTool()

    def GetToolList(self, selected=False, tool_type=None):
        if tool_type in (None, "TextPlus"):
            return {1: self._tool}
        return {}


class TimelineItem:
    def __init__(self, session: _Session, *, name: str, start: int, duration: int,
                 media: Optional[MediaPoolItem] = None, source_start: int = 0, kind: str = "clip"):
        self._session = session
        self._name = name
        self._start = start
        self._duration = duration
        self._media = media
        self._source_start = source_start
        self._kind = kind
        self.cdl: Optional[Dict[str, str]] = None  # node 1, as before
        self.cdls: Dict[int, Dict[str, str]] = {}
        self.nodes = 1
        self.luts: Dict[int, str] = {}
        self.markers: Dict[int, Dict[str, Any]] = {}
        self._comp = _FusionComp() if kind == "fusion_title" else None

    @_live
    def GetName(self):
        return self._name

    @_live
    def GetDuration(self):
        return self._duration

    @_live
    def GetStart(self):
        return self._start

    @_live
    def GetEnd(self):
        return self._start + self._duration

    @_live
    def GetLeftOffset(self):
        return self._source_start

    @_live
    def GetSourceStartFrame(self):
        return self._source_start

    @_live
    def GetMediaPoolItem(self):
        return self._media

    @_live
    def GetNumNodes(self):
        # A new clip has one node; the scripting API cannot add more (a test sets `nodes` to stand for a node
        # tree the owner made, or a grade template applied by hand).
        return self.nodes

    @_live
    def SetCDL(self, cdl):
        if not isinstance(cdl, dict) or set(cdl) - {"NodeIndex", "Slope", "Offset", "Power", "Saturation"}:
            return False
        if not str(cdl.get("NodeIndex")).isdigit() or not 1 <= int(cdl["NodeIndex"]) <= self.nodes:
            return False
        for key in ("Slope", "Offset", "Power"):
            if key in cdl and _triple(cdl[key]) is None:
                return False
        if "Saturation" in cdl:
            try:
                float(cdl["Saturation"])
            except (TypeError, ValueError):
                return False
        self.cdls[int(cdl["NodeIndex"])] = {k: str(v) for k, v in cdl.items()}
        if int(cdl["NodeIndex"]) == 1:
            self.cdl = self.cdls[1]
        return True

    @_live
    def SetLUT(self, nodeIndex, lutPath):
        if not isinstance(nodeIndex, int) or not 1 <= nodeIndex <= self.nodes:
            return False
        if not str(lutPath).lower().endswith(".cube") or not os.path.isfile(lutPath):
            return False
        self.luts[nodeIndex] = lutPath
        return True

    @_live
    def GetLUT(self, nodeIndex):
        return self.luts.get(nodeIndex, "")

    @_live
    def AddMarker(self, frameId, color, name, note, duration, customData=""):
        if frameId in self.markers or color not in MARKER_COLORS:
            return False
        self.markers[int(frameId)] = {"color": color, "duration": duration, "note": note, "name": name,
                                      "customData": customData}
        return True

    @_live
    def GetMarkers(self):
        return dict(self.markers)

    @_live
    def GetFusionCompCount(self):
        return 1 if self._comp else 0

    @_live
    def GetFusionCompByIndex(self, compIndex):
        return self._comp if self._comp and compIndex == 1 else None


class Timeline:
    def __init__(self, session: _Session, name: str, fps: float):
        self._session = session
        self._name = name
        self._fps = fps
        self._start_frame = int(TIMELINE_START_FRAME_HOURS * 3600 * round(fps))
        self._playhead = self._start_frame
        self.tracks: Dict[str, List[List[TimelineItem]]] = {"video": [[]], "audio": [[]], "subtitle": []}
        self.track_enabled: Dict[tuple, bool] = {("video", 1): True, ("audio", 1): True}
        self.markers: Dict[int, Dict[str, Any]] = {}
        self.transitions: List[Dict[str, Any]] = []
        self.settings: Dict[str, str] = {}

    def _end(self) -> int:
        ends = [i._start + i._duration for track in self.tracks["video"] + self.tracks["audio"] for i in track]
        return max(ends) if ends else self._start_frame

    @_live
    def GetName(self):
        return self._name

    @_live
    def GetStartFrame(self):
        return self._start_frame

    @_live
    def GetEndFrame(self):
        return self._end()

    @_live
    def GetSetting(self, settingName=None):
        settings = {"timelineFrameRate": f"{self._fps:g}", **self.settings}
        return settings if settingName is None else settings.get(settingName, "")

    @_live
    def SetSetting(self, settingName, settingValue):
        # Assumption: a timeline takes its own resolution once useCustomSettings is "1"; the frame rate is fixed.
        if settingName == "timelineFrameRate" or not isinstance(settingValue, str):
            return False
        if settingName != "useCustomSettings" and self.settings.get("useCustomSettings") != "1":
            return False
        self.settings[settingName] = settingValue
        return True

    @_live
    def GetTrackCount(self, trackType):
        return len(self.tracks.get(trackType, []))

    @_live
    def AddTrack(self, trackType, subTrackType=None):
        if trackType not in ("video", "audio", "subtitle"):
            return False
        self.tracks[trackType].append([])
        self.track_enabled[(trackType, len(self.tracks[trackType]))] = True
        return True

    @_live
    def SetTrackEnable(self, trackType, trackIndex, enabled):
        if (trackType, trackIndex) not in self.track_enabled:
            return False
        self.track_enabled[(trackType, trackIndex)] = bool(enabled)
        return True

    @_live
    def GetIsTrackEnabled(self, trackType, trackIndex):
        return self.track_enabled.get((trackType, trackIndex), False)

    @_live
    def GetItemListInTrack(self, trackType, index):
        tracks = self.tracks.get(trackType, [])
        if not 1 <= index <= len(tracks):
            return None
        return list(tracks[index - 1])

    @_live
    def AddMarker(self, frameId, color, name, note, duration, customData=""):
        frame = int(frameId)
        if frame in self.markers or color not in MARKER_COLORS or frame < 0 or int(duration) < 1:
            return False
        self.markers[frame] = {"color": color, "duration": int(duration), "note": note, "name": name,
                               "customData": customData}
        return True

    @_live
    def GetMarkers(self):
        return {k: dict(v) for k, v in self.markers.items()}

    @_live
    def GetCurrentTimecode(self):
        return _timecode(self._playhead, self._fps)

    @_live
    def SetCurrentTimecode(self, timecode):
        frame = _frame_of(str(timecode), self._fps)
        if frame is None or frame < self._start_frame:
            return False
        self._playhead = frame
        return True

    @_live
    def InsertFusionTitleIntoTimeline(self, titleName):
        """Assumption: the title goes on a new video track above the picture, at the playhead."""
        if titleName not in FUSION_TITLES:
            return None
        duration = int(round(FUSION_TITLES[titleName] * self._fps))
        self.tracks["video"].append([])
        self.track_enabled[("video", len(self.tracks["video"]))] = True
        item = TimelineItem(self._session, name=titleName, start=self._playhead, duration=duration, kind="fusion_title")
        self.tracks["video"][-1].append(item)
        return item

    @_live
    def InsertTitleIntoTimeline(self, titleName):
        return None  # only Fusion titles are offered by this stand-in


class Folder:
    def __init__(self, session: _Session, name: str):
        self._session = session
        self._name = name
        self.clips: List[MediaPoolItem] = []
        self.subfolders: List["Folder"] = []

    @_live
    def GetName(self):
        return self._name

    @_live
    def GetClipList(self):
        return list(self.clips)

    @_live
    def GetSubFolderList(self):
        return list(self.subfolders)


class MediaPool:
    def __init__(self, session: _Session, project: "Project"):
        self._session = session
        self._project = project
        self._root = Folder(session, "Master")
        self._current = self._root

    def _all_items(self) -> List[MediaPoolItem]:
        found, stack = [], [self._root]
        while stack:
            folder = stack.pop()
            found.extend(folder.clips)
            stack.extend(folder.subfolders)
        return found

    def _item_for(self, path: str) -> Optional[MediaPoolItem]:
        return next((i for i in self._all_items() if i._path == path), None)

    @_live
    def GetRootFolder(self):
        return self._root

    @_live
    def GetCurrentFolder(self):
        return self._current

    @_live
    def AddSubFolder(self, folder, name):
        if not isinstance(folder, Folder) or not name:
            return None
        sub = Folder(self._session, name)
        folder.subfolders.append(sub)
        return sub

    @_live
    def ImportMedia(self, items):
        if not isinstance(items, list):
            return None
        result = []
        for path in items:
            if not isinstance(path, str) or not os.path.isfile(path):
                continue
            existing = self._item_for(path)
            if existing is None:
                existing = MediaPoolItem(self._session, path)
                self._current.clips.append(existing)
            result.append(existing)
        return result

    @_live
    def CreateEmptyTimeline(self, name):
        return self._project._new_timeline(name)

    @_live
    def CreateTimelineFromClips(self, name, *clips):
        items = clips[0] if len(clips) == 1 and isinstance(clips[0], list) else list(clips)
        if not items or not all(isinstance(c, MediaPoolItem) for c in items):
            return None
        timeline = self._project._new_timeline(name)
        if timeline is None:
            return None
        for clip in items:
            frames = int(clip.GetClipProperty("Frames"))
            start = timeline._end()
            timeline.tracks["video"][0].append(TimelineItem(self._session, name=clip.GetName(), start=start,
                                                            duration=frames, media=clip))
            timeline.tracks["audio"][0].append(TimelineItem(self._session, name=clip.GetName(), start=start,
                                                            duration=frames, media=clip))
        return timeline

    @_live
    def AppendToTimeline(self, *args):
        timeline = self._project._current_timeline
        if timeline is None:
            return None
        infos = args[0] if len(args) == 1 and isinstance(args[0], list) else list(args)
        placed = []
        for info in infos:
            if isinstance(info, MediaPoolItem):
                info = {"mediaPoolItem": info, "startFrame": 0, "endFrame": int(info.GetClipProperty("Frames"))}
            if not isinstance(info, dict) or not isinstance(info.get("mediaPoolItem"), MediaPoolItem):
                return None
            clip = info["mediaPoolItem"]
            start, end = int(info.get("startFrame", 0)), int(info.get("endFrame", 0))
            if end <= start:
                return None
            media_type = int(info.get("mediaType", 0))  # 1 video only, 2 audio only
            track_index = int(info.get("trackIndex", 1))
            record = info.get("recordFrame")
            kinds = ["video"] if media_type == 1 else ["audio"] if media_type == 2 else ["video", "audio"]
            for kind in kinds:
                tracks = timeline.tracks[kind]
                if not 1 <= track_index <= len(tracks):
                    return None
                at = int(record) if record is not None else max(
                    [i._start + i._duration for i in tracks[track_index - 1]] or [timeline._start_frame])
                # assumption: endFrame is exclusive (duration = endFrame - startFrame)
                item = TimelineItem(self._session, name=clip.GetName(), start=at, duration=end - start,
                                    media=clip, source_start=start)
                tracks[track_index - 1].append(item)
                placed.append(item)
        return placed

    @_live
    def ImportTimelineFromFile(self, filePath, importOptions=None):
        options = importOptions or {}
        if not os.path.isfile(filePath) or not str(filePath).lower().endswith(".otio"):
            return None
        data = json.loads(Path(filePath).read_text(encoding="utf-8"))
        name = options.get("timelineName") or data.get("name") or "Timeline"
        fps = float(self._project._settings.get("timelineFrameRate", "24"))
        tracks = (data.get("tracks") or {}).get("children") or []
        clips_by_name: Dict[str, Dict[str, Any]] = {}
        # Each OTIO track becomes its own track, in file order (assumption: real Resolve does the same).
        planned: Dict[str, List[List[Dict[str, Any]]]] = {"video": [], "audio": []}
        transitions: List[Dict[str, Any]] = []
        for track in tracks:
            kind = "video" if track.get("kind") == "Video" else "audio"
            planned[kind].append([])
            position = 0
            for child in track.get("children") or []:
                if child.get("OTIO_SCHEMA", "").startswith("Transition"):
                    # Assumption: Resolve keeps an SMPTE dissolve as a cross dissolve; the stand-in only records it.
                    transitions.append({"track": (kind, len(planned[kind])), "at": position,
                                        "type": child.get("transition_type"), "name": child.get("name")})
                    continue
                rng = child.get("source_range") or {}
                rate = float(rng.get("duration", {}).get("rate") or 0)
                if rate and abs(rate - fps) > 0.01:
                    return None  # assumption: a rate that differs from the project's is not imported
                duration = int(round(float(rng.get("duration", {}).get("value") or 0)))
                if child.get("OTIO_SCHEMA", "").startswith("Gap"):
                    position += duration
                    continue
                source_start = int(round(float(rng.get("start_time", {}).get("value") or 0)))
                ref = child.get("media_reference") or (child.get("media_references") or {}).get(
                    child.get("active_media_reference_key") or "DEFAULT_MEDIA") or {}
                path = ref.get("target_url")
                if path:
                    clips_by_name[child.get("name", "")] = {"path": path}
                else:  # a clip without media: sync sound of the video clip with the same name
                    path = (clips_by_name.get(str(child.get("name", "")).removesuffix("_audio")) or {}).get("path")
                if not path or not os.path.isfile(path):
                    return None
                planned[kind][-1].append({"path": path, "start": position, "duration": duration,
                                          "source_start": source_start})
                position += duration
        timeline = self._project._new_timeline(name, fps)
        if timeline is None:
            return None
        timeline.transitions = transitions
        for kind, track_entries in planned.items():
            for index, entries in enumerate(track_entries):
                while len(timeline.tracks[kind]) <= index:
                    timeline.AddTrack(kind)
                for entry in entries:
                    media = self._item_for(entry["path"])
                    if media is None and options.get("importSourceClips", True):
                        imported = self.ImportMedia([entry["path"]]) or []
                        media = imported[0] if imported else None
                    if media is None:
                        return None
                    timeline.tracks[kind][index].append(TimelineItem(
                        self._session, name=media.GetName(), start=timeline._start_frame + entry["start"],
                        duration=entry["duration"], media=media, source_start=entry["source_start"]))
        self._project._current_timeline = timeline
        return timeline


class _RenderJob:
    def __init__(self, job_id: str, settings: Dict[str, Any], fmt: str, codec: str, timeline: Timeline):
        self.job_id = job_id
        self.settings = settings
        self.format = fmt
        self.codec = codec
        self.timeline = timeline
        self.status = "Ready"
        self.progress = 0
        self.error = ""
        self.process: Optional[subprocess.Popen] = None
        self.output = ""
        self.lock = threading.Lock()


class Project:
    def __init__(self, session: _Session, name: str):
        self._session = session
        self._name = name
        self._settings: Dict[str, str] = {"timelineFrameRate": "24", "timelineResolutionWidth": "1920",
                                          "timelineResolutionHeight": "1080"}
        self._timelines: List[Timeline] = []
        self._current_timeline: Optional[Timeline] = None
        self._media_pool = MediaPool(session, self)
        self._render: Dict[str, Any] = {}
        self._format, self._codec = "mp4", "H264"
        self._jobs: List[_RenderJob] = []
        self._job_counter = 0
        self._has_media = False

    def _new_timeline(self, name: str, fps: Optional[float] = None) -> Optional[Timeline]:
        if not name or any(t._name == name for t in self._timelines):
            return None
        timeline = Timeline(self._session, name, fps or float(self._settings["timelineFrameRate"]))
        self._timelines.append(timeline)
        self._current_timeline = timeline
        return timeline

    @_live
    def GetName(self):
        return self._name

    @_live
    def GetMediaPool(self):
        return self._media_pool

    @_live
    def GetSetting(self, settingName=None):
        return dict(self._settings) if settingName is None else self._settings.get(settingName, "")

    @_live
    def SetSetting(self, settingName, settingValue):
        if settingName not in self._settings:
            return False
        if settingName == "timelineFrameRate" and (self._timelines or self._media_pool._all_items()):
            return False  # Resolve locks the timeline frame rate once media or timelines exist
        self._settings[settingName] = str(settingValue)
        return True

    @_live
    def GetTimelineCount(self):
        return len(self._timelines)

    @_live
    def GetTimelineByIndex(self, idx):
        return self._timelines[idx - 1] if 1 <= idx <= len(self._timelines) else None

    @_live
    def GetCurrentTimeline(self):
        return self._current_timeline

    @_live
    def SetCurrentTimeline(self, timeline):
        if timeline not in self._timelines:
            return False
        self._current_timeline = timeline
        return True

    @_live
    def GetRenderFormats(self):
        return dict(RENDER_FORMATS)

    @_live
    def GetRenderCodecs(self, renderFormat):
        return dict(RENDER_CODECS.get(renderFormat, {}))

    @_live
    def SetCurrentRenderFormatAndCodec(self, format, codec):
        if codec not in RENDER_CODECS.get(format, {}).values():
            return False
        self._format, self._codec = format, codec
        return True

    @_live
    def SetRenderSettings(self, settings):
        if not isinstance(settings, dict) or set(settings) - RENDER_SETTING_KEYS:
            return False
        self._render.update(settings)
        return True

    @_live
    def AddRenderJob(self):
        if self._current_timeline is None or not self._render.get("TargetDir") or not self._render.get("CustomName"):
            return ""
        self._job_counter += 1
        job = _RenderJob(f"job-{self._job_counter:04d}", dict(self._render), self._format, self._codec,
                         self._current_timeline)
        self._jobs.append(job)
        return job.job_id

    @_live
    def GetRenderJobList(self):
        return [{"JobId": j.job_id, "TargetDir": j.settings.get("TargetDir"), "OutputFilename": j.output,
                 "RenderJobName": j.settings.get("CustomName")} for j in self._jobs]

    @_live
    def DeleteRenderJob(self, jobId):
        before = len(self._jobs)
        self._jobs = [j for j in self._jobs if j.job_id != jobId or j.status == "Rendering"]
        return len(self._jobs) < before

    @_live
    def StartRendering(self, *args, **kwargs):
        ids: List[str] = []
        for arg in args:
            if isinstance(arg, list):
                ids.extend(str(a) for a in arg)
            elif isinstance(arg, str):
                ids.append(arg)
        jobs = [j for j in self._jobs if not ids or j.job_id in ids]
        if not jobs or len(jobs) != (len(ids) or len(jobs)):
            return False
        for job in jobs:
            _start_job(self, job)
        return True

    @_live
    def StopRendering(self):
        for job in self._jobs:
            with job.lock:
                if job.status == "Rendering":
                    job.status = "Cancelled"
                    if job.process and job.process.poll() is None:
                        job.process.kill()
        return None  # the README says StopRendering returns None

    @_live
    def IsRenderingInProgress(self):
        return any(j.status == "Rendering" for j in self._jobs)

    @_live
    def GetRenderJobStatus(self, jobId):
        job = next((j for j in self._jobs if j.job_id == jobId), None)
        if job is None:
            return {}
        status = {"JobStatus": job.status, "CompletionPercentage": job.progress}
        if job.error:
            status["Error"] = job.error
        return status


def _start_job(project: Project, job: _RenderJob) -> None:
    """Render the timeline's picture (V1) and the topmost enabled audio track with ffmpeg, in a thread."""
    timeline = job.timeline
    fps = timeline._fps
    settings = job.settings
    width = int(settings.get("FormatWidth") or project._settings["timelineResolutionWidth"])
    height = int(settings.get("FormatHeight") or project._settings["timelineResolutionHeight"])
    rate = float(settings.get("FrameRate") or fps)
    ext = job.format
    out = os.path.join(settings["TargetDir"], f"{settings['CustomName']}.{ext}")
    job.output = out
    video = sorted(timeline.tracks["video"][0], key=lambda i: i._start)
    audio_tracks = [i for i, enabled in ((idx, timeline.track_enabled.get(("audio", idx + 1), True))
                                         for idx in range(len(timeline.tracks["audio"]))) if enabled]
    audio = sorted(timeline.tracks["audio"][audio_tracks[-1]], key=lambda i: i._start) if audio_tracks else []
    if not video or os.path.exists(out):
        job.status, job.error = "Failed", "nothing to render" if not video else "output exists"
        return
    os.makedirs(settings["TargetDir"], exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-n"]
    filters = []
    for n, item in enumerate(video):
        cmd += ["-ss", f"{item._source_start / fps:.4f}", "-t", f"{item._duration / fps:.4f}", "-i", item._media._path]
        filters.append(f"[{n}:v]scale={width}:{height},setsar=1,fps={rate:g}[v{n}]")
    vcount = len(video)
    for n, item in enumerate(audio):
        cmd += ["-ss", f"{item._source_start / fps:.4f}", "-t", f"{item._duration / fps:.4f}", "-i", item._media._path]
    concat_v = "".join(f"[v{n}]" for n in range(vcount)) + f"concat=n={vcount}:v=1:a=0[vout]"
    filters.append(concat_v)
    maps = ["-map", "[vout]"]
    if audio and settings.get("ExportAudio", True):
        for n in range(len(audio)):
            filters.append(f"[{vcount + n}:a]aresample=48000,aformat=channel_layouts=stereo[a{n}]")
        filters.append("".join(f"[a{n}]" for n in range(len(audio))) + f"concat=n={len(audio)}:v=0:a=1[aout]")
        maps += ["-map", "[aout]", "-c:a", "aac" if ext == "mp4" else "pcm_s16le"]
    vcodec = {"H264": "libx264", "H265": "libx264", "ProRes422HQ": "prores_ks", "ProRes422": "prores_ks"}[job.codec]
    cmd += ["-filter_complex", ";".join(filters), *maps, "-c:v", vcodec, "-pix_fmt",
            "yuv422p10le" if vcodec == "prores_ks" else "yuv420p", "-r", f"{rate:g}", out]
    job.status, job.progress = "Rendering", 0

    def run():
        try:
            with job.lock:
                if job.status != "Rendering":  # stopped (or Resolve closed) before ffmpeg started
                    return
                job.process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            _, err = job.process.communicate()
            if job.status == "Cancelled":
                if os.path.exists(out):
                    os.remove(out)
                return
            if job.status != "Rendering":  # Resolve closed mid-render: a partial file may be left, as in Resolve
                return
            if job.process.returncode == 0 and os.path.isfile(out):
                job.status, job.progress = "Complete", 100
            else:
                job.status, job.error = "Failed", (err or "ffmpeg failed").strip()[-300:]
        except Exception as exc:  # noqa: BLE001
            job.status, job.error = "Failed", repr(exc)

    delay = float(os.environ.get("FAKE_RESOLVE_RENDER_DELAY", "0"))
    threading.Thread(target=lambda: (time.sleep(delay), run()), daemon=True).start()


class ProjectManager:
    def __init__(self, session: _Session):
        self._session = session
        self._projects: Dict[str, Project] = {}
        self._current: Optional[Project] = None

    @_live
    def GetCurrentProject(self):
        return self._current

    @_live
    def CreateProject(self, projectName):
        if not projectName or projectName in self._projects:
            return None
        project = Project(self._session, projectName)
        self._projects[projectName] = project
        self._current = project
        return project

    @_live
    def LoadProject(self, projectName):
        project = self._projects.get(projectName)
        if project is None:
            return None
        self._current = project
        return project

    @_live
    def SaveProject(self):
        return self._current is not None

    @_live
    def CloseProject(self, project):
        if project is not self._current:
            return False
        self._current = None
        return True

    @_live
    def ExportProject(self, projectName, filePath, withStillsAndLUTs=True):
        project = self._projects.get(projectName)
        if project is None or os.path.exists(filePath):
            return False
        os.makedirs(os.path.dirname(filePath) or ".", exist_ok=True)
        Path(filePath).write_text(json.dumps({"stand_in_project": projectName,
                                              "timelines": [t._name for t in project._timelines]}))
        return True

    @_live
    def GetProjectListInCurrentFolder(self):
        return list(self._projects)


class Resolve:
    def __init__(self, version=(20, 2, 3, 6, "")):
        self._session = _Session()
        self._version = list(version)
        self._pm = ProjectManager(self._session)

    @_live
    def GetVersion(self):
        return list(self._version)

    @_live
    def GetVersionString(self):
        major, minor, patch, build, suffix = (list(self._version) + [0, 0, 0, 0, ""])[:5]
        return f"{major}.{minor}.{patch}{suffix}.{build}"

    @_live
    def GetProductName(self):
        return PRODUCT_NAME

    @_live
    def GetProjectManager(self):
        return self._pm

    @_live
    def GetMediaStorage(self):
        return None

    # ── test controls, not part of Resolve ──
    def close(self) -> None:
        """Simulate Resolve quitting: running renders stop, every call returns None."""
        for project in self._pm._projects.values():
            for job in project._jobs:
                with job.lock:
                    if job.status == "Rendering":
                        job.status, job.error = "Failed", "Resolve closed"
                        if job.process and job.process.poll() is None:
                            job.process.kill()
        self._session.alive = False

    def reopen(self) -> None:
        """Simulate Resolve starting again: projects are kept on disk, nothing is open."""
        self._session.alive = True
        self._pm._current = None


def has_ffmpeg() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
