"""The conform step: approved plans → Resolve commands, run before the render job.

The plan tests are pure. The dispatch tests run the real render dispatcher
against the real controller adapter on the strict stand-in (in one process),
so the commands, their payloads and the render check are all exercised.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import ModuleType

import pytest

from app.db.models import Event, Render, RenderStatus
from app.render.dispatcher import MANUAL_STEPS_PREFIX, RenderLifecycleError, dispatch_render
from app.resolve.client import ResolveResult
from app.resolve.conform import build_conform_plan
from app.tests.test_task10_reliability import _render_ready_task, _settings

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "resolve_controller"))
import fake_resolve  # noqa: E402
from controller import adapter as ad  # noqa: E402


def _inputs(tmp_path, *, lut_name=None, edit_seconds=12.0):
    clip_a, clip_b, unused = (str(tmp_path / n) for n in ("a.mov", "b.mov", "unused.mov"))
    profile = {"log": bool(lut_name), "conversion_lut": lut_name} if lut_name else {"log": False, "conversion_lut": None}
    return {
        "media_inventory": [{"sha256": "A", "file_path": clip_a}, {"sha256": "B", "file_path": clip_b}],
        "editing_plan": {"shots": [
            {"shot_id": "s1", "source_file_id": "A", "in_point_seconds": 0, "out_point_seconds": edit_seconds / 2},
            {"shot_id": "s2", "source_file_id": "B", "in_point_seconds": 0, "out_point_seconds": edit_seconds / 2},
        ]},
        "color_plan": {"color_correction_plan": {
            "per_shot": [
                {"shot_ref": "A", "file_path": clip_a, "camera_profile": profile},
                {"shot_ref": "B", "file_path": clip_b, "camera_profile": {"log": False}},
                {"shot_ref": "U", "file_path": unused, "camera_profile": {}},
            ],
            "cdl": [
                {"shot_ref": "A", "slope": 1.1, "offset": 0.0, "power": 1.0, "saturation": 1.0},
                {"shot_ref": "B", "slope": 0.9, "offset": 0.0, "power": 1.0, "saturation": 1.0},
                {"shot_ref": "U", "slope": 1.5, "offset": 0.0, "power": 1.0, "saturation": 1.0},
            ],
        }, "lut_suggestions": [{"name": "Cinematic-Teal-Orange", "purpose": "creative look"}]},
        "fusion_plan": {"title_design": {"text": "My Documentary"}, "motion_graphics_plan": {
            "lower_thirds": [{"template": "LowerThird01-LeftBar", "at_seconds": 4.0}],
            "outro": {"template": "Outro01-EndCard"}}},
        "audio_plan": {
            "audio_editing_plan": {"processed_audio_files": [
                {"source_path": clip_a, "processed_path": str(tmp_path / "a_clean.wav")}]},
            "sound_design_blueprint": {"timeline_markers": [
                {"frame": 0, "color": "Blue", "name": "Audio Mix: a.mov", "note": "-14 LUFS", "duration": 1},
                {"frame": 0, "color": "Blue", "name": "Audio Mix: b.mov", "note": "-14 LUFS", "duration": 1},
            ]},
        },
    }


def test_conform_plan_covers_grade_title_audio_and_markers(tmp_path):
    plan = build_conform_plan(_inputs(tmp_path), "Project Name", None)
    steps = {s.name: s for s in plan.steps}
    assert [s.command for s in plan.steps] == ["apply_grade", "insert_title", "place_audio", "add_markers"]
    grades = steps["grade"].payload["grades"]
    assert [g["source_path"] for g in grades] == [str(tmp_path / "a.mov"), str(tmp_path / "b.mov")]  # unused clip left out
    assert grades[0]["cdl"] == {"slope": 1.1, "offset": 0.0, "power": 1.0, "saturation": 1.0}
    assert steps["title"].payload == {"title_name": "Text+", "text": "My Documentary", "record_frame": 0}
    markers = steps["markers"].payload["markers"]
    assert len(markers) == 1 and "Audio Mix: a.mov" in markers[0]["note"] and "Audio Mix: b.mov" in markers[0]["note"]
    # Lower thirds and the end card are not automated: they are manual steps. Looks are never applied.
    assert any("LowerThird01-LeftBar" in m for m in plan.manual_steps)
    assert any("Outro01-EndCard" in m for m in plan.manual_steps)
    assert not any("Teal" in m for m in plan.manual_steps)


def test_conversion_lut_is_sent_only_when_its_file_is_in_the_lut_folder(tmp_path):
    luts = tmp_path / "luts"
    luts.mkdir()
    missing = build_conform_plan(_inputs(tmp_path, lut_name="Sony-SLog3"), "P", str(luts))
    assert "lut_path" not in missing.steps[0].payload["grades"][0]
    assert any("Sony-SLog3" in m and "no Sony-SLog3.cube" in m for m in missing.manual_steps)
    (luts / "Sony-SLog3.cube").write_text("LUT_3D_SIZE 2\n" + "0 0 0\n" * 8)
    found = build_conform_plan(_inputs(tmp_path, lut_name="Sony-SLog3"), "P", str(luts))
    assert found.steps[0].payload["grades"][0]["lut_path"] == str(luts / "Sony-SLog3.cube")
    assert not any("Sony-SLog3" in m for m in found.manual_steps)


def test_short_edit_gets_the_title_as_a_manual_step_and_silent_plan_places_no_audio(tmp_path):
    data = _inputs(tmp_path, edit_seconds=4.0)
    data["audio_plan"] = {"audio_editing_plan": {"silent": True, "processed_audio_files": []}}
    plan = build_conform_plan(data, "P", None)
    assert [s.command for s in plan.steps] == ["apply_grade"]
    assert any("shorter than a 5-second title" in m for m in plan.manual_steps)


# ── the dispatcher with the real adapter on the stand-in ──────────────


class AdapterClient:
    """Stands in for the outbox + controller process: runs each command on a real adapter at once."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.sent = []
        self._commands = {}

    def enqueue(self, command, project_id=None, critical=False, **kwargs):
        payload = dict(command.payload)
        if critical:
            payload["critical"] = True
        self.sent.append((command.command, payload, kwargs.get("idempotency_key")))
        self._commands[command.command_id] = (command.command, payload)
        return command.command_id

    def wait_result(self, command_id, timeout_seconds, poll_interval_seconds=1.0, description=""):
        name, payload = self._commands[command_id]
        result = self.adapter.execute(command_id, name, payload)
        return ResolveResult(command_id=command_id, ok=result.ok, value=result.value, error=result.error)


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    if not fake_resolve.has_ffmpeg():
        pytest.skip("ffmpeg and ffprobe are needed")
    resolve = fake_resolve.Resolve(version=(20, 2, 3, 6, ""))
    module = ModuleType("DaVinciResolveScript")
    module.scriptapp = lambda name: resolve
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", module)
    report = {
        "schema_version": ad.REPORT_SCHEMA_VERSION, "status": "PASS",
        "resolve": {"version": "20.2.3", "version_fields": [20, 2, 3], "edition": fake_resolve.PRODUCT_NAME, "studio": True},
        "checks": [{"name": n, "status": "PASS"} for n in ad.REQUIRED_CHECKS],
        "features": {n: {"status": "PASS"} for n in ad.OPTIONAL_FEATURES},
    }
    verified = tmp_path / "verified.json"
    import json
    verified.write_text(json.dumps(report), encoding="utf-8")
    adapter = ad.ResolveAdapter(str(verified), str(tmp_path / "archive"))
    assert adapter.connect()
    return resolve, adapter


def _timeline_in_resolve(db, project, adapter, tmp_path):
    """What the timeline stage leaves in Resolve: the project, the media and the OTIO edit."""
    from app.agents.input_builder import build_agent_input
    from app.media.otio_export import export_blueprint_to_otio
    from app.db.models import Task
    from app.workflow.stages import WorkflowStage

    render_task = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.RENDER)).first()
    data = build_agent_input(db, render_task)
    paths = {m["sha256"]: m["file_path"] for m in data["media_inventory"]}
    shots = [{**s, "source_file_path": paths[s["source_file_id"]]} for s in data["editing_plan"]["shots"]]
    otio = tmp_path / "edit.otio"
    export_blueprint_to_otio({}, shots, str(otio), project_name=f"{project.slug}_timeline", fps=30.0)
    base = {"expected_project_name": project.name, "project_name": project.name, "name": project.name}
    assert adapter.execute("t1", "create_project", {**base, "settings": {"timelineFrameRate": "30"}}).ok
    result = adapter.execute("t2", "import_otio", {**base, "otio_path": str(otio), "timeline_name": f"{project.slug}_timeline"})
    assert result.ok, result.error


def _resolve_settings():
    return _settings(RENDER_MODE="resolve", RENDER_STATUS_POLL_INTERVAL_SECONDS="0.05",
                     RENDER_COMMAND_ACK_TIMEOUT_SECONDS="5", RENDER_TIMEOUT_SECONDS="60")


def test_manual_steps_stop_the_render_until_the_owner_retries(db, tmp_path, stand_in):
    resolve, adapter = stand_in
    project, root, task = _render_ready_task(db, tmp_path, "conform-manual")
    _timeline_in_resolve(db, project, adapter, tmp_path)
    client = AdapterClient(adapter)
    with _resolve_settings():
        with pytest.raises(RenderLifecycleError) as stopped:
            dispatch_render(db, task, project, exports_root=str(root / "09_Exports"), client=client)
    assert str(stopped.value).startswith(MANUAL_STEPS_PREFIX)
    first = db.query(Render).filter(Render.task_id == task.id).one()
    assert first.status == RenderStatus.FAILED
    assert "shorter than a 5-second title" in first.error  # the fixture edit is 5 s
    assert "render_add_job" not in [name for name, _, _ in client.sent]  # nothing was rendered
    assert db.query(Event).filter(Event.event_type == "resolve_manual_steps").count() == 1

    # The owner does the step in Resolve and presses Retry: the same steps are now confirmed.
    with _resolve_settings():
        render = dispatch_render(db, task, project, exports_root=str(root / "09_Exports"), client=client)
    assert render.status == RenderStatus.COMPLETED, render.error
    assert render.command_ids["conform"]["confirmed_by_retry"] is True
    assert abs(render.duration_seconds - 5.0) < 0.15
    assert (render.width, render.height) == (1920, 1080)
    assert Path(render.file_path).is_file()
    keys = [key for name, _, key in client.sent if name == "render_add_job"]
    assert keys == [f"{render.idempotency_key}:add"]


def test_a_conform_command_that_fails_in_resolve_stops_the_render(db, tmp_path, stand_in, monkeypatch):
    resolve, adapter = stand_in
    project, root, task = _render_ready_task(db, tmp_path, "conform-fail")
    _timeline_in_resolve(db, project, adapter, tmp_path)
    from app.resolve import conform

    def plan_with_missing_audio(input_data, project_name, lut_folder, kind="main"):
        plan = conform.ConformPlan()
        source = input_data["media_inventory"][0]["file_path"]
        plan.steps.append(conform.ConformStep("audio", "place_audio", {"placements": [
            {"source_path": source, "cleaned_path": str(tmp_path / "missing.wav")}]}))
        return plan

    monkeypatch.setattr(conform, "build_conform_plan", plan_with_missing_audio)
    client = AdapterClient(adapter)
    with _resolve_settings():
        with pytest.raises(RenderLifecycleError, match="conform audio"):
            dispatch_render(db, task, project, exports_root=str(root / "09_Exports"), client=client)
    render = db.query(Render).filter(Render.task_id == task.id).one()
    assert render.status == RenderStatus.FAILED and "cleaned audio not found" in render.error
    assert render.command_ids["conform"]["steps"] == {"audio": "failed"}
    assert [name for name, _, _ in client.sent] == ["place_audio"]


def test_a_render_shorter_than_the_approved_edit_is_not_accepted(db, tmp_path, stand_in, monkeypatch):
    resolve, adapter = stand_in
    project, root, task = _render_ready_task(db, tmp_path, "conform-short")
    _timeline_in_resolve(db, project, adapter, tmp_path)
    from app.resolve import conform
    monkeypatch.setattr(conform, "build_conform_plan", lambda *a, **k: conform.ConformPlan())
    # Someone trims the timeline in Resolve after approval: the last 2 seconds are gone.
    timeline = resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
    for kind in ("video", "audio"):
        for item in timeline.GetItemListInTrack(kind, 1):
            item._duration -= 60
    client = AdapterClient(adapter)
    with _resolve_settings():
        with pytest.raises(RenderLifecycleError):
            dispatch_render(db, task, project, exports_root=str(root / "09_Exports"), client=client)
    render = db.query(Render).filter(Render.task_id == task.id).one()
    assert render.status == RenderStatus.NEEDS_REVIEW
    assert "approved edit is 5.00 s" in render.error
    time.sleep(0.1)


def test_timeline_stage_builds_the_project_and_the_edit_in_resolve(db, tmp_path, stand_in):
    from app.agents.input_builder import build_agent_input
    from app.db.base import SessionLocal
    from app.db.models import Task
    from app.workflow.execution import _execute_resolve_timeline
    from app.workflow.stages import WorkflowStage

    resolve, adapter = stand_in
    project, root, _ = _render_ready_task(db, tmp_path, "timeline-stage")
    task = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.RESOLVE_TIMELINE)).first()
    data = build_agent_input(db, task)
    client = AdapterClient(adapter)
    with _resolve_settings():
        result = _execute_resolve_timeline(db, task, data, session_factory=SessionLocal, controller_client=client)
    assert result.ok, result.error
    assert [name for name, _, _ in client.sent] == ["open_project", "import_media", "import_otio", "save_project"]
    assert client.sent[0][1]["create_if_missing"] is True
    opened = resolve.GetProjectManager().GetCurrentProject()
    assert opened.GetName() == project.name and opened.GetSetting("timelineFrameRate") == "30"
    timeline = opened.GetCurrentTimeline()
    assert timeline.GetName() == f"{project.slug}_timeline_v1"  # each run makes a new, numbered timeline (Phase 7)
    assert len(timeline.GetItemListInTrack("video", 1)) == len(data["editing_plan"]["shots"])
    assert len(timeline.GetItemListInTrack("audio", 1)) == len(data["editing_plan"]["shots"])  # camera sound, linked
