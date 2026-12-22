"""The Resolve controller against the strict stand-in (resolve_controller/fake_resolve.py).

The stand-in implements only the methods in Resolve's published scripting
README, refuses wrong arguments, and renders with ffmpeg. These tests show the
controller's commands work end to end on it. They do not show anything about a
real Resolve: that needs the probe on the editing computer.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "resolve_controller"))

from controller import adapter as ad  # noqa: E402
from controller.paths import PathMap, PathMapError, localize_otio, parse_path_map  # noqa: E402
import fake_resolve  # noqa: E402

pytestmark = pytest.mark.skipif(not fake_resolve.has_ffmpeg(), reason="ffmpeg and ffprobe are needed")

FPS = 30
PROJECT = "Standin Project"
TIMELINE = "standin_timeline"


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("media")
    clip_a, clip_b = folder / "clip_a.mp4", folder / "clip_b.mp4"
    for clip, colour, tone in ((clip_a, "blue", 440), (clip_b, "green", 660)):
        _ffmpeg("-f", "lavfi", "-i", f"color=c={colour}:s=640x360:r={FPS}:d=8", "-f", "lavfi",
                "-i", f"sine=frequency={tone}:duration=8", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", str(clip))
    clean_a = folder / "clip_a_clean.wav"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=330:duration=8", "-ar", "48000", "-ac", "2", str(clean_a))
    return {"a": str(clip_a), "b": str(clip_b), "clean_a": str(clean_a), "folder": folder}


def _report(version=(20, 2, 3), features=None, **overrides):
    report = {
        "schema_version": ad.REPORT_SCHEMA_VERSION,
        "status": "PASS",
        "generated_at": "2026-12-21T00:00:00+00:00",
        "resolve": {"version": ".".join(map(str, version)), "version_fields": list(version),
                    "edition": fake_resolve.PRODUCT_NAME, "studio": True},
        "checks": [{"name": n, "status": "PASS"} for n in sorted(ad.REQUIRED_CHECKS)],
        "features": {n: {"status": "PASS"} for n in ad.OPTIONAL_FEATURES},
    }
    for name, status in (features or {}).items():
        report["features"][name] = {"status": status}
    report.update(overrides)
    return report


@pytest.fixture
def resolve(monkeypatch):
    instance = fake_resolve.Resolve(version=(20, 2, 3, 6, ""))
    module = ModuleType("DaVinciResolveScript")
    module.scriptapp = lambda name: instance if name == "Resolve" else None
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", module)
    return instance


def _adapter(tmp_path, report=None, path_map=None):
    verified = tmp_path / "RESOLVE_API_VERIFIED.json"
    verified.write_text(json.dumps(report or _report()), encoding="utf-8")
    return ad.ResolveAdapter(str(verified), str(tmp_path / "14_Archive"), path_map=path_map)


def _otio(tmp_path, media, shots):
    from app.media.otio_export import export_blueprint_to_otio

    path = tmp_path / "timeline.otio"
    export_blueprint_to_otio({}, shots, str(path), project_name=TIMELINE, fps=float(FPS))
    return str(path)


def _shots(media):
    return [
        {"shot_id": "s1", "source_file_path": media["a"], "in_point_seconds": 1.0, "out_point_seconds": 4.0},
        {"shot_id": "s2", "source_file_path": media["b"], "in_point_seconds": 0.0, "out_point_seconds": 2.0},
        {"shot_id": "s3", "source_file_path": media["a"], "in_point_seconds": 5.0, "out_point_seconds": 7.0},
    ]


def _run(adapter, command, **payload):
    base = {"expected_project_name": PROJECT, "project_name": PROJECT, "expected_timeline_name": TIMELINE,
            "timeline_name": TIMELINE}
    return adapter.execute(f"cmd-{command}-{time.monotonic_ns()}", command, {**base, **payload})


def _timeline_project(tmp_path, media, resolve, **adapter_kwargs):
    adapter = _adapter(tmp_path, **adapter_kwargs)
    assert adapter.connect()
    created = _run(adapter, "create_project", name=PROJECT,
                   settings={"timelineFrameRate": str(FPS), "timelineResolutionWidth": "1920", "timelineResolutionHeight": "1080"})
    assert created.ok, created.error
    imported = _run(adapter, "import_media", files=[media["a"], media["b"]])
    assert imported.ok, imported.error
    result = _run(adapter, "import_otio", otio_path=_otio(tmp_path, media, _shots(media)))
    assert result.ok, result.error
    return adapter


def _timeline(resolve):
    return resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()


# ── paths ──────────────────────────────────────────────────────────────


def test_path_map_translates_both_ways_and_refuses_unshared_paths(tmp_path):
    paths = PathMap(parse_path_map("/app/projects => /Volumes/Studio/projects; /app/projects/luts => /Volumes/LUTs"))
    assert paths.to_local("/app/projects/p1/clip.mov") == "/Volumes/Studio/projects/p1/clip.mov"
    assert paths.to_local("/app/projects/luts/a.cube") == "/Volumes/LUTs/a.cube"  # longest prefix wins
    assert paths.to_server("/Volumes/Studio/projects/p1/out.mp4") == "/app/projects/p1/out.mp4"
    with pytest.raises(PathMapError):
        paths.to_local("/etc/passwd")
    with pytest.raises(ValueError):
        parse_path_map("no arrow here")
    payload = paths.map_payload({"files": ["/app/projects/a.mov"], "grades": [{"source_path": "/app/projects/a.mov",
                                 "lut_path": "/app/projects/luts/x.cube", "cdl": {"slope": 1}}], "name": "/app/projects"})
    assert payload["files"] == ["/Volumes/Studio/projects/a.mov"]
    assert payload["grades"][0]["lut_path"] == "/Volumes/LUTs/x.cube"
    assert payload["name"] == "/app/projects"  # only path keys are translated


def test_localize_otio_writes_a_translated_copy_and_keeps_the_original(tmp_path):
    original = tmp_path / "t.otio"
    original.write_text(json.dumps({"tracks": {"children": [{"children": [
        {"media_reference": {"target_url": "/srv/p/clip.mov"}}]}]}}), encoding="utf-8")
    copy = localize_otio(str(original), PathMap(parse_path_map("/srv/p => /Volumes/p")))
    assert copy != str(original)
    assert "/Volumes/p/clip.mov" in Path(copy).read_text(encoding="utf-8")
    assert "/srv/p/clip.mov" in original.read_text(encoding="utf-8")
    assert localize_otio(str(original), PathMap([])) == str(original)


# ── the probe report and versions ──────────────────────────────────────


def test_report_validation_rejects_old_format_old_version_and_missing_checks():
    assert ad.validate_verified_report(_report()) == []
    assert any("format" in e for e in ad.validate_verified_report(_report(schema_version=1)))
    assert any("older than 20" in e for e in ad.validate_verified_report(_report(version=(19, 1, 4))))
    missing = _report()
    missing["checks"] = [c for c in missing["checks"] if c["name"] != "render_cancel"]
    assert any("render_cancel" in e for e in ad.validate_verified_report(missing))
    assert ad.validate_verified_report(_report(version=(21, 0, 0))) == []  # 21 is accepted once probed


def test_controller_runs_only_on_the_version_the_probe_passed(tmp_path, resolve):
    adapter = _adapter(tmp_path, _report(version=(20, 3, 0)))
    assert not adapter.connect()
    summary = adapter.status_summary()
    assert summary["running_version"] == "20.2.3"
    assert summary["problems"] == ["Resolve 20.2.3 is running but the probe passed on 20.3.0; run the probe again after a Resolve update"]
    result = adapter.execute("c1", "ping", {})
    assert not result.ok and "not-connected" in result.error
    adapter = _adapter(tmp_path, _report(version=(20, 2, 3)))
    assert adapter.connect()
    assert adapter.execute("c2", "ping", {}).ok
    assert adapter.status_summary()["edition"] == fake_resolve.PRODUCT_NAME


def test_without_a_passing_report_nothing_runs(tmp_path, resolve):
    adapter = ad.ResolveAdapter(str(tmp_path / "missing.json"), str(tmp_path))
    assert not adapter.connect()
    result = adapter.execute("c1", "ping", {})
    assert not result.ok and result.error.startswith("resolve-api-not-verified")
    adapter = _adapter(tmp_path, _report(status="FAIL"))
    assert not adapter.is_verified
    assert adapter.execute("c2", "unknown_command", {}).error == "no handler for command 'unknown_command'"


def test_no_command_deletes_or_publishes():
    for name in set(ad.ALLOWED_COMMANDS) | set(ad._HANDLERS):
        assert not any(word in name for word in ("delete", "remove", "publish", "upload"))
    from app.resolve.client import ALLOWED_COMMANDS as server_side
    assert set(server_side) == set(ad.ALLOWED_COMMANDS)  # one allow-list on both sides


# ── project, media and timeline ────────────────────────────────────────


def test_project_settings_media_and_the_real_otio_export_conform_on_the_stand_in(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    project = resolve.GetProjectManager().GetCurrentProject()
    assert project.GetSetting("timelineFrameRate") == str(FPS)
    timeline = _timeline(resolve)
    clips = timeline.GetItemListInTrack("video", 1)
    start = timeline.GetStartFrame()
    assert [(c.GetStart() - start, c.GetDuration()) for c in clips] == [(0, 90), (90, 60), (150, 60)]
    assert [ad._source_start(c) for c in clips] == [30, 0, 150]
    # The same command again does not import a second timeline.
    again = _run(adapter, "import_otio", otio_path=_otio(tmp_path, media, _shots(media)))
    assert again.ok and again.value["already_imported"]
    assert project.GetTimelineCount() == 1
    check = adapter.verify_timeline(expected_clip_count=3, expected_duration_frames=210)
    assert check["ok"], check


def test_otio_at_a_different_frame_rate_is_refused(tmp_path, media, resolve):
    adapter = _adapter(tmp_path)
    assert adapter.connect()
    assert _run(adapter, "create_project", name=PROJECT, settings={"timelineFrameRate": "24"}).ok
    result = _run(adapter, "import_otio", otio_path=_otio(tmp_path, media, _shots(media)))
    assert not result.ok and "ImportTimelineFromFile returned None" in result.error


def test_mutating_commands_check_the_open_project_and_timeline(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    wrong_project = adapter.execute("c1", "add_markers", {"expected_project_name": "Other", "markers": []})
    assert not wrong_project.ok and "project identity mismatch" in wrong_project.error
    wrong_timeline = adapter.execute("c2", "add_markers", {"expected_project_name": PROJECT,
                                                          "expected_timeline_name": "other", "markers": []})
    assert not wrong_timeline.ok and "timeline identity mismatch" in wrong_timeline.error
    no_name = adapter.execute("c3", "save_project", {})
    assert not no_name.ok and "expected_project_name is required" in no_name.error


def test_critical_commands_write_a_drp_first_and_stop_if_they_cannot(tmp_path, media, resolve, monkeypatch):
    adapter = _timeline_project(tmp_path, media, resolve)
    marker = {"frame": 10, "name": "m", "custom_data": "davance:m"}
    result = _run(adapter, "add_markers", markers=[marker], critical=True)
    assert result.ok, result.error
    backup = Path(result.value["backup_path"])
    assert backup.is_file() and backup.stat().st_size > 0 and backup.suffix == ".drp"
    monkeypatch.setattr(type(adapter._pm), "ExportProject", lambda self, *a, **k: False)
    blocked = _run(adapter, "add_markers", markers=[{"frame": 20, "name": "n"}], critical=True)
    assert not blocked.ok and "backup failed" in blocked.error
    assert 20 not in _timeline(resolve).GetMarkers()  # the command did not run


# ── conform commands ───────────────────────────────────────────────────


def test_apply_grade_sets_the_cdl_and_lut_on_every_cut_from_the_source(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    lut = tmp_path / "convert.cube"
    lut.write_text("LUT_3D_SIZE 2\n" + "\n".join(f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)) + "\n")
    grades = [{"source_path": media["a"], "cdl": {"slope": 1.2, "offset": 0.0, "power": 1.0, "saturation": 0.9},
               "lut_path": str(lut)}]
    result = _run(adapter, "apply_grade", grades=grades)
    assert result.ok, result.error
    assert result.value["clips"] == 2  # clip A is cut twice
    clips = _timeline(resolve).GetItemListInTrack("video", 1)
    assert clips[0].cdl["Slope"] == "1.2 1.2 1.2" and clips[0].cdl["Saturation"] == "0.9"
    assert clips[0].luts == {1: str(lut)} and clips[2].luts == {1: str(lut)}
    assert clips[1].cdl is None  # clip B was not in the grades
    missing = _run(adapter, "apply_grade", grades=[{**grades[0], "lut_path": str(tmp_path / "nope.cube")}])
    assert not missing.ok and "LUT file not found" in missing.error
    unused = _run(adapter, "apply_grade", grades=[{"source_path": str(tmp_path / "other.mov"), "cdl": {}}])
    assert not unused.ok and "no timeline clip comes from" in unused.error


def test_a_feature_the_probe_did_not_pass_becomes_a_manual_step(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve, report=_report(features={"lut": "FAIL", "fusion_title": "NOT_TESTED"}))
    grade = {"source_path": media["a"], "cdl": {"slope": 1.1}}
    assert _run(adapter, "apply_grade", grades=[grade]).ok  # CDL alone is fine
    refused = _run(adapter, "apply_grade", grades=[{**grade, "lut_path": "/x.cube"}])
    assert not refused.ok and refused.error.startswith("unsupported: lut")
    assert refused.value["manual_steps"] == [ad.MANUAL_STEPS["lut"]]
    title = _run(adapter, "insert_title", text="Hello")
    assert title.error.startswith("unsupported: fusion_title")


def test_insert_title_sets_the_text_and_is_safe_to_repeat(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    first = _run(adapter, "insert_title", title_name="Text+", text="My Film", record_frame=0)
    assert first.ok, first.error
    second = _run(adapter, "insert_title", title_name="Text+", text="My Film", record_frame=0)
    assert second.ok and second.value["already_inserted"]
    timeline = _timeline(resolve)
    titles = [i for t in range(2, timeline.GetTrackCount("video") + 1) for i in timeline.GetItemListInTrack("video", t)]
    assert len(titles) == 1 and titles[0].GetStart() == timeline.GetStartFrame()
    assert len(timeline.GetItemListInTrack("video", 1)) == 3  # the picture is untouched


def test_markers_are_added_once_and_a_clash_is_reported(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    markers = [{"frame": 0, "name": "Audio Mix", "note": "-14 LUFS", "custom_data": "davance:audio:0"}]
    assert _run(adapter, "add_markers", markers=markers).ok
    again = _run(adapter, "add_markers", markers=markers)
    assert again.ok and again.value["markers"][0]["result"] == "already there"
    assert len(_timeline(resolve).GetMarkers()) == 1
    clash = _run(adapter, "add_markers", markers=[{"frame": 0, "name": "Other", "custom_data": "x"}])
    assert not clash.ok and "already has another marker" in clash.error


def test_place_audio_lines_up_cleaned_sound_and_mutes_camera_sound_only_when_complete(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    placements = [{"source_path": media["a"], "cleaned_path": media["clean_a"]}]
    partial = _run(adapter, "place_audio", placements=placements)
    assert partial.ok, partial.error
    timeline = _timeline(resolve)
    picture = timeline.GetItemListInTrack("video", 1)
    placed = timeline.GetItemListInTrack("audio", partial.value["track"])
    assert [(i.GetStart(), i.GetDuration(), ad._source_start(i)) for i in placed] == [
        (picture[0].GetStart(), 90, 30), (picture[2].GetStart(), 60, 150)]
    assert partial.value["camera_sound_switched_off"] is False  # clip B has no cleaned sound
    assert partial.value["kept_camera_sound_for"] == [picture[1].GetName()]
    again = _run(adapter, "place_audio", placements=placements)
    assert again.ok and all(p["already_placed"] for p in again.value["placed"])
    assert len(timeline.GetItemListInTrack("audio", partial.value["track"])) == 2


# ── render ─────────────────────────────────────────────────────────────


def _wait(adapter, job, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = _run(adapter, "render_status", job_id=job)
        if status.ok and status.value["status"] in {"completed", "failed", "cancelled"}:
            return status
        time.sleep(0.2)
    raise AssertionError("render did not finish")


def test_render_uses_documented_settings_and_produces_the_planned_file(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    assert _run(adapter, "place_audio", placements=[{"source_path": media["a"], "cleaned_path": media["clean_a"]},
                                                     {"source_path": media["b"], "cleaned_path": media["clean_a"]}]).ok
    output = tmp_path / "exports" / "film_v01_youtube_16x9.mp4"
    settings = {"VideoCodec": "h264", "FormatWidth": 1280, "FormatHeight": 720, "FrameRate": FPS}
    added = _run(adapter, "render_add_job", output_path=str(output), settings=settings)
    assert added.ok, added.error
    assert added.value["format"] == "mp4" and added.value["codec"] == "H264"
    assert _run(adapter, "render_start", job_id=added.value["job_id"]).ok
    assert _wait(adapter, added.value["job_id"]).value["status"] == "completed"
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration",
                                       "-of", "json", str(output)], capture_output=True, text=True, check=True).stdout)
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (1280, 720)
    assert abs(float(probe["format"]["duration"]) - 7.0) < 0.1  # 3 s + 2 s + 2 s
    assert any(s["codec_type"] == "audio" for s in probe["streams"])
    again = _run(adapter, "render_add_job", output_path=str(output), settings=settings)
    assert not again.ok and "already exists" in again.error  # never overwrites


def test_master_preset_renders_quicktime_prores(tmp_path, media, resolve):
    adapter = _timeline_project(tmp_path, media, resolve)
    added = _run(adapter, "render_add_job", output_path=str(tmp_path / "film_v01_master.mov"),
                 settings={"VideoCodec": "prores", "FormatWidth": 640, "FormatHeight": 360, "FrameRate": FPS})
    assert added.ok, added.error
    assert added.value["format"] == "mov" and added.value["codec"].startswith("ProRes")


def test_cancel_stops_the_render_and_leaves_no_file(tmp_path, media, resolve, monkeypatch):
    monkeypatch.setenv("FAKE_RESOLVE_RENDER_DELAY", "1.5")
    adapter = _timeline_project(tmp_path, media, resolve)
    output = tmp_path / "cancel.mp4"
    job = _run(adapter, "render_add_job", output_path=str(output), settings={"VideoCodec": "h264"}).value["job_id"]
    assert _run(adapter, "render_start", job_id=job).ok
    cancelled = _run(adapter, "render_cancel", job_id=job)
    assert cancelled.ok, cancelled.error
    assert cancelled.value["status"]["status"] == "cancelled"
    time.sleep(2.0)
    assert not output.exists()


def test_resolve_closing_mid_render_is_reported_and_the_controller_reconnects(tmp_path, media, resolve, monkeypatch):
    monkeypatch.setenv("FAKE_RESOLVE_RENDER_DELAY", "1.0")
    adapter = _timeline_project(tmp_path, media, resolve)
    job = _run(adapter, "render_add_job", output_path=str(tmp_path / "crash.mp4"), settings={"VideoCodec": "h264"}).value["job_id"]
    assert _run(adapter, "render_start", job_id=job).ok
    resolve.close()
    lost = _run(adapter, "render_status", job_id=job)
    assert not lost.ok and "not-connected" in lost.error
    resolve.reopen()
    # Back again with no project open: the job cannot be confirmed, so nothing is reported as finished.
    after = _run(adapter, "render_status", job_id=job)
    assert not after.ok and "project identity mismatch" in after.error
    assert adapter._alive()


def test_files_named_in_results_are_reported_in_server_paths(tmp_path, media, resolve):
    server_root = "/srv/projects"
    paths = PathMap(parse_path_map(f"{server_root} => {media['folder'].as_posix()}; /srv/out => {tmp_path.as_posix()}"))
    adapter = _adapter(tmp_path, path_map=paths)
    assert adapter.connect()
    assert _run(adapter, "create_project", name=PROJECT, settings={"timelineFrameRate": str(FPS)}).ok
    imported = _run(adapter, "import_media", files=[f"{server_root}/clip_a.mp4"])
    assert imported.ok, imported.error
    assert imported.value["files"] == [f"{server_root}/clip_a.mp4"]
    outside = _run(adapter, "import_media", files=["/home/someone/clip.mov"])
    assert not outside.ok and outside.error.startswith("path-not-shared")


# ── the probe ──────────────────────────────────────────────────────────


def test_probe_passes_on_the_stand_in_and_writes_the_verified_report(tmp_path, media, resolve):
    from probe import verify_api

    output = tmp_path / "RESOLVE_API_VERIFIED.json"
    photo = tmp_path / "probe_photo.jpg"  # Phase 10: the optional Photo page check gets a generated photo
    _ffmpeg("-f", "lavfi", "-i", "testsrc=s=800x600:d=1", "-frames:v", "1", str(photo))
    code = verify_api.main(["--test-clip", media["a"], "--work-dir", str(tmp_path / "work"), "--fps", str(FPS),
                            "--output", str(output), "--test-photo", str(photo)])
    assert code == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert ad.validate_verified_report(report) == []
    assert all(f["status"] == "PASS" for f in report["features"].values())
    matrix = (tmp_path / "work" / "RESOLVE_CAPABILITY_MATRIX.md").read_text(encoding="utf-8")
    assert "test stand-in, not DaVinci Resolve" in matrix
    assert "hostname" not in json.dumps(report)  # nothing identifying the machine
    adapter = ad.ResolveAdapter(str(output), str(tmp_path / "archive"))
    assert adapter.connect()  # the controller accepts the report the probe wrote


def test_probe_fails_closed_on_resolve_19(tmp_path, media, monkeypatch):
    from probe import verify_api

    old = fake_resolve.Resolve(version=(19, 1, 4, 11, ""))
    module = ModuleType("DaVinciResolveScript")
    module.scriptapp = lambda name: old
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", module)
    output = tmp_path / "RESOLVE_API_VERIFIED.json"
    code = verify_api.main(["--test-clip", media["a"], "--work-dir", str(tmp_path / "work"), "--output", str(output)])
    assert code == 2 and not output.exists()
    report = json.loads((tmp_path / "work" / "RESOLVE_ACCEPTANCE_REPORT.json").read_text(encoding="utf-8"))
    assert any("older than 20" in e for e in report["validation_errors"])


def test_stand_in_refuses_methods_resolve_does_not_have(resolve):
    pm = resolve.GetProjectManager()
    project = pm.CreateProject("strict")
    for invented in ("OpenProject", "ImportOTIO", "AddClipsToMediaPool"):
        assert not hasattr(pm, invented) and not hasattr(project, invented)
        assert not hasattr(project.GetMediaPool(), invented)
    assert project.SetRenderSettings({"VideoCodec": "h264"}) is False  # not a SetRenderSettings key
    assert shutil.which("ffmpeg")
    assert os.path.basename(fake_resolve.__file__) == "fake_resolve.py"


def test_open_project_creates_it_with_settings_only_when_asked_and_missing(tmp_path, resolve):
    adapter = _adapter(tmp_path)
    assert adapter.connect()
    missing = _run(adapter, "open_project", name=PROJECT)
    assert not missing.ok and "no project with that name" in missing.error
    created = _run(adapter, "open_project", name=PROJECT, create_if_missing=True, settings={"timelineFrameRate": "25"})
    assert created.ok and created.value["created"] is True
    assert resolve.GetProjectManager().GetCurrentProject().GetSetting("timelineFrameRate") == "25"
    resolve.GetProjectManager().CloseProject(resolve.GetProjectManager().GetCurrentProject())
    reopened = _run(adapter, "open_project", name=PROJECT, create_if_missing=True, settings={"timelineFrameRate": "25"})
    assert reopened.ok and "created" not in reopened.value  # opened, not created twice
