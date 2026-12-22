"""Resolve workstation probe.

Runs the controller's own command handlers on a throwaway project, so a pass
proves the code the controller will run, on this Resolve. It writes
RESOLVE_API_VERIFIED.json only when every required check passes. Optional
features (CDL, LUT, title, audio placement) are recorded as PASS or FAIL; the
controller turns a feature that did not pass into a manual step.

The probe never deletes anything. It leaves the throwaway project in Resolve's
project list (delete it by hand) and reopens the project that was open before.

Example (clip of at least 5 seconds, any common camera format):
    python -m probe.verify_api --test-clip /Volumes/Studio/probe/clip.mov --work-dir /Volumes/Studio/probe
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import struct
import sys
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from controller import adapter as ad  # noqa: E402
from probe.matrix import render_matrix  # noqa: E402

CORE_ORDER = [
    "disposable_project", "project_settings", "media_import", "otio_timeline_import", "marker",
    "project_save", "drp_backup", "render_queue", "render_cancel",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check(report: Dict[str, Any], name: str, status: str, detail: str = "", evidence: Any = None) -> None:
    checks = report.setdefault("checks", [])
    entry = {"name": name, "status": status.upper(), "detail": detail, "evidence": evidence}
    existing = next((c for c in checks if c.get("name") == name), None)
    if existing is None:
        checks.append(entry)
    else:
        existing.update(entry)


def _feature(report: Dict[str, Any], name: str, status: str, detail: str = "") -> None:
    report.setdefault("features", {})[name] = {"status": status.upper(), "detail": detail}


class ProbeFailure(Exception):
    def __init__(self, check: str, detail: str):
        super().__init__(f"{check}: {detail}")
        self.check, self.detail = check, detail


def _write_otio(path: Path, clip: str, fps: int, cut_seconds: int = 2) -> None:
    """Two cuts from the test clip on V1 and its sound on A1, written as plain OTIO JSON."""
    def rt(value: int) -> Dict[str, Any]:
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(fps), "value": float(value)}

    def clip_entry(name: str, start: int, with_media: bool) -> Dict[str, Any]:
        entry: Dict[str, Any] = {
            "OTIO_SCHEMA": "Clip.1", "name": name, "metadata": {}, "effects": [], "markers": [], "enabled": True,
            "source_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(start), "duration": rt(cut_seconds * fps)},
        }
        if with_media:  # Clip.1 layout: every OTIO reader accepts it and upgrades it itself
            entry["media_reference"] = {"OTIO_SCHEMA": "ExternalReference.1", "target_url": clip,
                                        "available_range": None, "metadata": {}, "name": ""}
        return entry

    def track(name: str, kind: str, audio: bool) -> Dict[str, Any]:
        children = [clip_entry(f"shot{i + 1}{'_audio' if audio else ''}", i * cut_seconds * fps, not audio) for i in range(2)]
        return {"OTIO_SCHEMA": "Track.1", "name": name, "kind": kind, "children": children, "metadata": {},
                "effects": [], "markers": [], "enabled": True, "source_range": None}

    data = {"OTIO_SCHEMA": "Timeline.1", "name": "probe", "metadata": {}, "global_start_time": None,
            "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "metadata": {}, "effects": [], "markers": [],
                       "enabled": True, "source_range": None,
                       "children": [track("V1", "Video", False), track("A1", "Audio", True)]}}
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _write_identity_lut(path: Path, size: int = 2) -> None:
    lines = ['TITLE "davance probe identity"', f"LUT_3D_SIZE {size}"]
    for b in range(size):
        for g in range(size):
            for r in range(size):
                lines.append(f"{r / (size - 1):.6f} {g / (size - 1):.6f} {b / (size - 1):.6f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_tone(path: Path, seconds: float) -> None:
    rate = 48000
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        frames = bytearray()
        for i in range(int(rate * seconds)):
            sample = int(3000 * math.sin(2 * math.pi * 440 * i / rate))
            frames += struct.pack("<hh", sample, sample)
        out.writeframes(bytes(frames))


class Probe:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.work = Path(args.work_dir).expanduser().resolve()
        self.report: Dict[str, Any] = {
            "schema_version": ad.REPORT_SCHEMA_VERSION,
            "status": "FAIL",
            "generated_at": _now(),
            "workstation": {"platform": platform.platform(), "python_version": platform.python_version()},
            "resolve": {"version": None, "version_fields": None, "edition": None, "studio": False},
            "checks": [],
            "features": {},
        }
        for name in sorted(ad.REQUIRED_CHECKS):
            _check(self.report, name, "NOT_RUN", "not reached")
        for name in sorted(ad.OPTIONAL_FEATURES):
            _feature(self.report, name, "NOT_TESTED", "not reached")
        # The adapter whose handlers the probe runs. It is not "verified"; the probe calls handlers directly.
        self.adapter = ad.ResolveAdapter(str(self.work / "no-report.json"), str(self.work / "archive"))

    def run(self, handler: str, payload: Dict[str, Any]) -> Tuple[bool, Any, Optional[str]]:
        try:
            ok, value, error, _ = ad._HANDLERS[handler](self.adapter, payload)
        except Exception as exc:  # noqa: BLE001
            return False, None, f"exception: {exc!r}"
        return ok, value, error

    def must(self, check: str, handler: str, payload: Dict[str, Any]) -> Any:
        ok, value, error = self.run(handler, payload)
        if not ok:
            raise ProbeFailure(check, error or "failed")
        return value

    # ── connection ──────────────────────────────────────────────────────
    def connect(self) -> bool:
        python_ok = sys.version_info[:2] >= (3, 9)
        _check(self.report, "python_compatibility", "PASS" if python_ok else "FAIL", f"Python {platform.python_version()}")
        try:
            import DaVinciResolveScript as dvr
        except Exception as exc:  # noqa: BLE001
            _check(self.report, "resolve_import", "FAIL",
                   f"cannot import DaVinciResolveScript ({exc!r}); set RESOLVE_SCRIPT_API, RESOLVE_SCRIPT_LIB and PYTHONPATH")
            return False
        _check(self.report, "resolve_import", "PASS", "DaVinciResolveScript imported")
        resolve = dvr.scriptapp("Resolve")
        if resolve is None:
            _check(self.report, "resolve_connection", "FAIL",
                   "Resolve is not running, or Preferences > System > General > External scripting is not set to Local")
            return False
        _check(self.report, "resolve_connection", "PASS", "connected")
        raw_version = resolve.GetVersion()
        fields = ad._version_fields(raw_version)
        text = resolve.GetVersionString() or ad.version_text(fields)
        self.report["resolve"].update({"version": text, "version_fields": fields})
        version_ok = bool(fields) and fields[0] >= ad.MIN_MAJOR_VERSION
        _check(self.report, "resolve_version", "PASS" if version_ok else "FAIL", f"{text} (needs {ad.MIN_MAJOR_VERSION} or later)")
        product = resolve.GetProductName()
        studio = bool(product and "studio" in str(product).lower())
        self.report["resolve"].update({"edition": product, "studio": studio})
        _check(self.report, "resolve_studio", "PASS" if studio else "FAIL", f"{product!r}")
        pm = resolve.GetProjectManager()
        if pm is None or not version_ok or not studio:
            return False
        self.adapter._resolve, self.adapter._pm = resolve, pm
        self.adapter.running_version = fields
        return True

    # ── core checks ─────────────────────────────────────────────────────
    def core(self) -> None:
        args, pm = self.args, self.adapter._pm
        fps = int(args.fps)
        name = f"DavanceProbe_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self.report["disposable_project"] = name
        project = pm.CreateProject(name)
        if project is None or ad.ResolveAdapter._object_name(project) != name:
            raise ProbeFailure("disposable_project", "CreateProject did not create and open the throwaway project")
        _check(self.report, "disposable_project", "PASS", name)

        settings = {"timelineFrameRate": str(fps), "timelineResolutionWidth": "1280", "timelineResolutionHeight": "720"}
        for key, value in settings.items():
            if not project.SetSetting(key, value) or str(project.GetSetting(key)) != value:
                raise ProbeFailure("project_settings", f"{key}={value} was not accepted")
        _check(self.report, "project_settings", "PASS", ", ".join(f"{k}={v}" for k, v in settings.items()))

        value = self.must("media_import", "import_media", {"files": [args.test_clip]})
        _check(self.report, "media_import", "PASS", f"{value.get('imported')} clip(s)")

        otio = self.work / f"{name}.otio"
        _write_otio(otio, args.test_clip, fps)
        timeline_name = f"{name} timeline"
        value = self.must("otio_timeline_import", "import_otio", {"otio_path": str(otio), "timeline_name": timeline_name})
        timeline = project.GetCurrentTimeline()
        clips = timeline.GetItemListInTrack("video", 1) or [] if timeline is not None else []
        audio = timeline.GetItemListInTrack("audio", 1) or [] if timeline is not None else []
        if ad.ResolveAdapter._object_name(timeline) != timeline_name or len(clips) != 2:
            raise ProbeFailure("otio_timeline_import", f"expected 2 cuts on V1 of {timeline_name!r}, got {len(clips)}")
        starts = [int(c.GetStart()) - int(timeline.GetStartFrame()) for c in clips]
        if starts != [0, 2 * fps] or [int(c.GetDuration()) for c in clips] != [2 * fps, 2 * fps]:
            raise ProbeFailure("otio_timeline_import", f"cuts landed at {starts}, expected [0, {2 * fps}] each {2 * fps} frames")
        if ad._source_start(clips[1]) != 2 * fps:
            raise ProbeFailure("otio_timeline_import", f"second cut starts {ad._source_start(clips[1])} frames into the clip, expected {2 * fps}")
        _check(self.report, "otio_timeline_import", "PASS", f"2 cuts on V1, {len(audio)} on A1, source in-points read back")
        self.timeline_name = timeline_name

        marker = {"frame": fps, "color": "Blue", "name": "Davance probe", "note": "probe", "duration": 1, "custom_data": "davance:probe"}
        self.must("marker", "add_markers", {"markers": [marker]})
        self.must("marker", "add_markers", {"markers": [marker]})  # a repeat must not fail or duplicate
        if len(timeline.GetMarkers() or {}) != 1:
            raise ProbeFailure("marker", "repeating the marker command added a second marker")
        _check(self.report, "marker", "PASS", "added, read back, and a repeat left one marker")

        if not pm.SaveProject():
            raise ProbeFailure("project_save", "SaveProject returned False")
        _check(self.report, "project_save", "PASS", "saved")

        drp = self.adapter._backup("probe0001", str(self.work / "archive"))
        if not drp:
            raise ProbeFailure("drp_backup", "ExportProject did not write a non-empty .drp")
        _check(self.report, "drp_backup", "PASS", Path(drp).name, {"size": os.path.getsize(drp)})

    def features(self) -> None:
        args = self.args
        cdl = {"slope": [1.05, 1.0, 0.95], "offset": [0.0, 0.0, 0.01], "power": [1.0, 1.0, 1.0], "saturation": 1.1}
        self._try_feature("cdl", "apply_grade", {"grades": [{"source_path": args.test_clip, "cdl": cdl}]},
                          lambda v: f"CDL set on {v.get('clips')} cut(s)")
        lut = self.work / "davance_probe_identity.cube"
        _write_identity_lut(lut)
        self._try_feature("lut", "apply_grade", {"grades": [{"source_path": args.test_clip, "cdl": cdl, "lut_path": str(lut)}]},
                          lambda v: f"LUT set on {v.get('clips')} cut(s)")
        title = {"title_name": "Text+", "text": "Davance probe", "record_frame": 0}
        if self._try_feature("fusion_title", "insert_title", title, lambda v: f"Text+ at the start reads {v.get('text')!r}"):
            ok, value, _ = self.run("insert_title", title)  # a repeat must not add a second title
            if not ok or not value.get("already_inserted"):
                _feature(self.report, "fusion_title", "FAIL", "repeating the title command added a second title")
        tone = self.work / "davance_probe_clean.wav"
        _write_tone(tone, 5.0)
        place = {"placements": [{"source_path": args.test_clip, "cleaned_path": str(tone)}]}
        if self._try_feature("audio_placement", "place_audio", place, lambda v: f"{len(v.get('placed', []))} cut(s) on A{v.get('track')}"):
            ok, value, _ = self.run("place_audio", place)
            if not ok or not all(p.get("already_placed") for p in value.get("placed", [])):
                _feature(self.report, "audio_placement", "FAIL", "repeating the audio command placed the sound twice")

    def photo(self) -> None:
        """Optional: the Photo page, on a copy of the test photo (the photo itself is only read)."""
        photo = self.args.test_photo
        if not photo:
            _feature(self.report, "photo", "NOT_TESTED", "give --test-photo to check the Photo page")
            return
        stamp = datetime.now().strftime("%H%M%S")
        album = f"Davance probe photos {stamp}"
        steps = [
            ("photo_album", {"album_name": album, "photos": [{"path": photo}]}),
            ("photo_apply", {"album_name": album, "version": "probe", "recipes": [{
                "file_path": photo, "cdl": {"NodeIndex": "1", "Slope": "1.05 1.0 0.95", "Offset": "0 0 0",
                                            "Power": "1 1 1", "Saturation": "1.0"},
                "properties": {"SourceLooksEnabled": True, "SourceLookType": "PHOTO_LOOK_WARM"}}]}),
            ("photo_preview", {"file_path": photo, "output_path": str(self.work / f"photo_preview_{stamp}.jpg"),
                               "max_dimension": 800}),
        ]
        for handler, payload in steps:
            ok, value, error = self.run(handler, payload)
            if not ok:
                _feature(self.report, "photo", "FAIL", f"{handler}: {error or 'failed'}")
                return
        target = self.work / f"photo_export_{stamp}"
        ok, started, error = self.run("photo_export", {"album_name": f"{album} export", "target_dir": str(target),
                                                       "files": [photo], "settings": {"format": "jpeg", "quality": 90}})
        if not ok:
            _feature(self.report, "photo", "FAIL", f"photo_export: {error or 'failed'}")
            return
        deadline = time.monotonic() + self.args.render_timeout
        status: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            ok, status, error = self.run("photo_export_status", {"job_id": started["job_id"], "target_dir": str(target),
                                                                 "files": [photo]})
            if not ok or status.get("status") in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.5)
        files = (status or {}).get("files") or []
        if not ok or (status or {}).get("status") != "completed" or len(files) != 1 or os.path.getsize(files[0]) <= 0:
            _feature(self.report, "photo", "FAIL", f"photo export ended {(status or {}).get('status')!r}: {error or ''}")
            return
        _feature(self.report, "photo", "PASS", f"album, version, preview and a {os.path.getsize(files[0])}-byte export")

    def _try_feature(self, name: str, handler: str, payload: Dict[str, Any], describe: Callable[[Any], str]) -> bool:
        ok, value, error = self.run(handler, payload)
        _feature(self.report, name, "PASS" if ok else "FAIL", describe(value) if ok else (error or "failed"))
        return ok

    def render(self) -> None:
        out_dir = self.work / "render"
        stamp = datetime.now().strftime("%H%M%S")
        output = out_dir / f"probe_{stamp}.mp4"
        settings = {"VideoCodec": "h264", "FormatWidth": 1280, "FormatHeight": 720, "FrameRate": int(self.args.fps)}
        job = self.must("render_queue", "render_add_job", {"output_path": str(output), "settings": settings})["job_id"]
        self.must("render_queue", "render_start", {"job_id": job})
        status = self._wait(job, self.args.render_timeout)
        if status.get("status") != "completed" or not output.is_file() or output.stat().st_size <= 0:
            raise ProbeFailure("render_queue", f"job {job} ended {status.get('status')!r}; output exists: {output.is_file()}")
        _check(self.report, "render_queue", "PASS", f"job finished, {output.stat().st_size} bytes",
               {"output": output.name, "size": output.stat().st_size})

        cancel_out = out_dir / f"probe_{stamp}_cancel.mp4"
        job = self.must("render_cancel", "render_add_job", {"output_path": str(cancel_out), "settings": settings})["job_id"]
        self.must("render_cancel", "render_start", {"job_id": job})
        value = self.must("render_cancel", "render_cancel", {"job_id": job, "wait_seconds": 30})
        final = (value.get("status") or {}).get("status")
        if final == "completed":
            raise ProbeFailure("render_cancel", "the job finished before it could be stopped; use a longer test clip")
        _check(self.report, "render_cancel", "PASS", f"stopped; Resolve reports {final!r}")

    def _wait(self, job: str, timeout: float) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout
        value: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            ok, value, _ = self.run("render_status", {"job_id": job})
            if ok and value.get("status") in {"completed", "failed", "cancelled"}:
                return value
            time.sleep(0.5)
        return {"status": "timeout", **(value or {})}

    # ── run ─────────────────────────────────────────────────────────────
    def execute(self) -> Dict[str, Any]:
        self.work.mkdir(parents=True, exist_ok=True)
        if not self.args.test_clip or not os.path.isfile(self.args.test_clip):
            _check(self.report, "disposable_project", "FAIL", "--test-clip must name an existing clip of at least 5 seconds")
            return self.report
        self.args.test_clip = str(Path(self.args.test_clip).resolve())
        if self.args.test_photo:
            if not os.path.isfile(self.args.test_photo):
                _feature(self.report, "photo", "FAIL", "--test-photo must name an existing photo")
                self.args.test_photo = None
            else:
                self.args.test_photo = str(Path(self.args.test_photo).resolve())
        if not self.connect():
            return self.report
        pm = self.adapter._pm
        previous = ad.ResolveAdapter._object_name(pm.GetCurrentProject())
        self.report["previous_project_was_open"] = previous is not None
        try:
            self.core()
            self.features()
            self.photo()
            self.render()
            pm.SaveProject()
        except ProbeFailure as failure:
            _check(self.report, failure.check, "FAIL", failure.detail)
        except Exception as exc:  # noqa: BLE001
            reached = next((n for n in CORE_ORDER if self._status(n) == "NOT_RUN"), "disposable_project")
            _check(self.report, reached, "FAIL", f"exception: {exc!r}")
        finally:
            if previous and previous != self.report.get("disposable_project"):
                self.report["previous_project_reopened"] = pm.LoadProject(previous) is not None
        return self.report

    def _status(self, name: str) -> str:
        return next((c["status"] for c in self.report["checks"] if c["name"] == name), "NOT_RUN")


def finish(report: Dict[str, Any], args: argparse.Namespace) -> int:
    errors = ad.validate_verified_report({**report, "status": "PASS"})
    report["validation_errors"] = errors
    report["status"] = "PASS" if not errors else "FAIL"
    work = Path(args.work_dir).expanduser()
    work.mkdir(parents=True, exist_ok=True)
    (work / "RESOLVE_ACCEPTANCE_REPORT.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (work / "RESOLVE_CAPABILITY_MATRIX.md").write_text(render_matrix(report), encoding="utf-8")
    print(render_matrix(report))
    if report["status"] == "PASS":
        output = Path(args.output).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(f"PASS: the controller may now run on this Resolve. Verified report: {output}")
        return 0
    print("FAIL: the verified report was not written; the controller stays switched off.", file=sys.stderr)
    return 2


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Check that the controller works with this Resolve.")
    parser.add_argument("--test-clip", required=True, help="A clip of at least 5 seconds (it is only read).")
    parser.add_argument("--work-dir", default="davance_probe", help="Folder for the probe's files, backup and test renders.")
    parser.add_argument("--fps", type=int, default=24, help="Timeline frame rate for the throwaway project.")
    parser.add_argument("--test-photo", default=None, help="Optional: a photo (it is only read) to check the Photo page.")
    parser.add_argument("--output", default="RESOLVE_API_VERIFIED.json", help="Written only when every required check passes.")
    parser.add_argument("--render-timeout", type=float, default=300.0, help="Seconds to wait for the test render.")
    args = parser.parse_args(argv)
    print("=== DAVANCE Resolve workstation probe ===")
    return finish(Probe(args).execute(), args)


if __name__ == "__main__":
    sys.exit(main())
