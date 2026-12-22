"""Regression tests for the defects found in the pre-Phase-1 audit.

Each test reproduces a failure seen on a live project. Clips are generated
with ffmpeg on demand, the same way as the shared fixtures.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app.agents.a02_real import A02Real
from app.agents.a05_real import A05Real
from app.agents.a06_real import A06Real
from app.agents.a07_real import A07Real
from app.agents.a08_real import A08Real
from app.db.models import AgentOutput, ApprovalDecision, Project, ProjectAsset, Render, Task
from app.workflow.states import TaskStatus
from app.media import engine
from app.media.audio import measure_loudness
from app.media.audio_cleanup import cleanup_audio
from app.render.dispatcher import RenderDispatchError, dispatch_render
from app.render.post_render_qc import post_render_qc
from app.tests._fixtures import ensure_fixtures
from app.workflow import machine
from app.workflow.stages import WorkflowStage
from scripts.worker_loop import run_worker_once


# ─── helpers ──────────────────────────────────────────────────────────────


def _clip(path: Path, *, seconds: int = 4, audio: str | None = "tone", volume: str = "1.0", source: str = "testsrc") -> str:
    """Write a 640x360 clip. audio: "tone", "silent" (silent track) or None (no track)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{source}=duration={seconds}:size=640x360:rate=30"]
    if audio == "tone":
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-af", f"volume={volume}"]
    elif audio == "silent":
        cmd += ["-f", "lavfi", "-t", str(seconds), "-i", "anullsrc=r=48000:cl=stereo"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast"]
    cmd += ["-c:a", "aac", "-shortest"] if audio else ["-an"]
    subprocess.run([*cmd, str(path)], check=True, capture_output=True, timeout=60)
    return str(path)


def _inventory(paths: list[str]) -> list[dict]:
    files = [{"file_path": p, "sha256": engine.compute_sha256(p)} for p in paths]
    result = A02Real().run({"files": files})
    assert result.ok, result.error
    return result.output_json["media_inventory"]


def _audio_input(root: Path, paths: list[str], rights: list[dict] | None = None, assets: list[dict] | None = None) -> dict:
    return {
        "media_inventory": _inventory(paths),
        "rights_report": rights or [],
        "asset_inventory": assets or [],
        "brief": {"type": "youtube_essay", "name": "Audio"},
        "project_root": str(root),
    }


def _project_with_clips(db, root: Path, clips: list[str], *, cleared: bool = True, name: str = "Defects",
                        target_duration: float | None = None) -> Project:
    engine.init_project_folders(str(root))
    evidence = root / "12_License_Evidence" / "owner.txt"
    evidence.write_text("owner footage")
    project = machine.create_project(
        db, name=name, slug=name.lower().replace(" ", "-"), project_type="youtube_essay",
        brief={"render_preset": "youtube_16x9"}, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360",
        target_platforms={"youtube": True}, **({"target_duration": target_duration} if target_duration else {}),
    )
    project.root_path = str(root)
    for clip in clips:
        db.add(ProjectAsset(
            project_id=project.id, folder="02_Raw_Footage", file_path=clip,
            sha256=engine.compute_sha256(clip), size=os.path.getsize(clip), mime="video/mp4",
            evidence_pointer=str(evidence) if cleared else None,
            metadata_json={"license_type": "owner-owned"} if cleared else {},
        ))
    db.commit()
    machine.advance(db, project.id)
    return project


def _latest(db, project_id: str, stage: WorkflowStage) -> Task | None:
    db.expire_all()
    return (
        db.query(Task).filter(Task.project_id == project_id, Task.stage == int(stage))
        .order_by(Task.created_at.desc(), Task.id.desc()).first()
    )


def _drain(db, limit: int = 20) -> None:
    for _ in range(limit):
        if not run_worker_once(db, worker_id="defect-worker"):
            return


def _decide(db, project_id: str, approval_type: str, stage: WorkflowStage, decision=ApprovalDecision.APPROVE) -> None:
    task = _latest(db, project_id, stage)
    output = db.get(AgentOutput, task.output_id)
    machine.record_approval(
        db, project_id=project_id, approval_type=approval_type, artifact_ref=f"agent_outputs:{output.id}",
        artifact_version=output.artifact_version, decision=decision,
    )
    machine.advance(db, project_id)


def _run_to_render_qc(db, project_id: str) -> None:
    _drain(db)
    for approval_type, stage in (
        ("editing_plan", WorkflowStage.EDITING_PLAN),
        ("color_grade", WorkflowStage.COLOR),
        ("audio_mix", WorkflowStage.AUDIO),
        ("final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW),
    ):
        _decide(db, project_id, approval_type, stage)
        _drain(db)


# ─── audio ────────────────────────────────────────────────────────────────


def test_silent_track_measures_as_no_value_not_infinity(tmp_path):
    measured = measure_loudness(_clip(tmp_path / "silent.mp4", audio="silent"))
    assert measured.lufs is None or math.isfinite(measured.lufs)
    json.dumps(measured.to_sourced(), allow_nan=False)


@pytest.mark.parametrize("audio,volume", [("silent", "1.0"), ("tone", "0.01"), (None, "1.0")])
def test_audio_agent_survives_silent_quiet_and_missing_audio(tmp_path, audio, volume):
    clip = _clip(tmp_path / "02_Raw_Footage" / "clip.mp4", audio=audio, volume=volume)
    result = A06Real().run(_audio_input(tmp_path, [clip]))
    assert result.ok, result.error
    json.dumps(result.output_json, allow_nan=False)  # PostgreSQL rejects NaN/Infinity


def test_cleanup_does_not_silence_a_quiet_recording(tmp_path):
    quiet = _clip(tmp_path / "quiet.mp4", volume="0.01")
    result = cleanup_audio(quiet, str(tmp_path / "out.wav"), target_lufs=-16.0)
    assert result.error is None
    assert result.measured_lufs is not None and math.isfinite(result.measured_lufs)
    assert abs(result.measured_lufs - -16.0) <= 2.0


def test_each_clip_reports_its_own_loudness(tmp_path):
    loud = _clip(tmp_path / "02_Raw_Footage" / "loud.mp4")
    soft = _clip(tmp_path / "02_Raw_Footage" / "soft.mp4", volume="0.1", source="testsrc2")
    result = A06Real().run(_audio_input(tmp_path, [loud, soft]))
    assert result.ok, result.error
    values = [row["loudness_lufs"]["value"] for row in result.output_json["audio_level_report"]]
    assert len(values) == 2 and abs(values[0] - values[1]) > 10


def test_every_clip_is_processed_not_just_the_first_five(tmp_path):
    clips = [
        _clip(tmp_path / "02_Raw_Footage" / f"c{i}.mp4", seconds=2, source=src)
        for i, src in enumerate(["testsrc", "testsrc2", "smptebars", "rgbtestsrc", "yuvtestsrc"])
    ]
    clips.append(_clip(tmp_path / "02_Raw_Footage" / "c6.mp4", seconds=3, source="smptehdbars"))
    data = _audio_input(tmp_path, clips)
    for item in data["media_inventory"]:
        item["duplicate_of"] = None
    result = A06Real().run(data)
    assert result.ok, result.error
    assert len(result.output_json["audio_level_report"]) == 6


def test_raw_video_is_never_placed_as_music(tmp_path):
    clip = _clip(tmp_path / "02_Raw_Footage" / "clip.mp4")
    rights = [{"asset_ref": clip, "rights_state": "CLEARED"}]
    assets = [{"asset_ref": clip, "file_path": clip, "folder": "02_Raw_Footage"}]
    result = A06Real().run(_audio_input(tmp_path, [clip], rights, assets))
    assert result.ok and result.output_json["music_placement"] == []


def test_stereo_loudness_agrees_with_ffmpeg(tmp_path):
    """A mono downmix read 3 LU low, so stereo deliveries were 3 dB too loud."""
    path = tmp_path / "stereo.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=1000:duration=8:sample_rate=48000",
         "-af", "pan=stereo|c0=c0|c1=c0", str(path)], check=True, timeout=60,
    )
    report = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True, timeout=60,
    ).stderr
    reference = float(report.rpartition("I:")[2].split()[0])
    assert abs(measure_loudness(str(path)).lufs - reference) < 0.3


def test_scene_cuts_are_found_where_the_footage_changes(tmp_path):
    path = tmp_path / "cuts.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=30",
         "-f", "lavfi", "-i", "color=blue:duration=3:size=640x360:rate=30",
         "-f", "lavfi", "-i", "smptebars=duration=3:size=640x360:rate=30",
         "-filter_complex", "[0][1][2]concat=n=3:v=1:a=0", "-c:v", "libx264", "-preset", "ultrafast", str(path)],
        check=True, capture_output=True, timeout=60,
    )
    assert engine.detect_scenes(str(path)) == pytest.approx([0.0, 3.0, 6.0], abs=0.05)


# ─── honest labels ────────────────────────────────────────────────────────


def test_best_shot_score_is_not_invented(tmp_path):
    item = _inventory([ensure_fixtures()[0]])[0]
    assert item["best_shot_score"] is None, "no shot-quality analysis exists yet"


def test_fusion_templates_are_not_claimed_as_verified():
    result = A05Real().run({"brief": {"name": "X", "type": "youtube_essay"}, "editing_plan": {}})
    assert result.ok
    assert result.output_json["fusion_workflow"]["templates_verified"] is False
    assert all(r["verified"] is False for r in result.output_json["template_recommendations"])


def test_pre_render_qc_reports_the_measured_resolution():
    clip = ensure_fixtures()[0]
    media = _inventory([clip])
    result = A07Real().run({
        "media_inventory": media, "rights_report": [],
        "editing_plan": {"shots": [{"source_file_id": media[0]["sha256"]}], "timeline_structure": {"total_duration_seconds": 4}},
        "brief": {"resolution": "1920x1080", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    row = next(c for c in result.output_json["qc_report"] if c["name"] == "resolution")
    assert row["passed"] is False and "640x360" in str(row["measured"])
    assert "all assets match" not in (row["detail"] or "")


def test_expired_licence_given_as_a_plain_date_is_blocked(tmp_path):
    (tmp_path / "ev.txt").write_text("x")
    result = A08Real().run({"project_root": str(tmp_path), "assets": [
        {"asset_ref": "song.mp3", "license_type": "CC0-1.0", "evidence_pointer": "ev.txt", "expires_at": "2020-01-01"},
    ]})
    assert result.output_json["rights_report"][0]["rights_state"] == "BLOCKED"


# ─── AI client ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("provider,key", [("openai", ""), ("no-such-provider", "k")])
def test_misconfigured_ai_provider_is_an_error_not_a_silent_mock(monkeypatch, provider, key):
    from app.ai import client as ai_client
    from app.config import get_settings

    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv("LLM_API_KEY", key)
    get_settings.cache_clear()
    ai_client.reset_llm()
    try:
        with pytest.raises(Exception) as err:
            ai_client.get_llm()
        assert "LLM_" in str(err.value)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        ai_client.reset_llm()


def test_ai_cost_and_tokens_reach_the_run_result(monkeypatch):
    from app.agents.a03_real import A03Real
    from app.ai import client as ai_client

    class Paid(ai_client.MockLLMProvider):
        name = "paid-test"

        def structured(self, *args, **kwargs):
            result = super().structured(*args, **kwargs)
            result.cost_usd, result.prompt_tokens, result.completion_tokens = 0.25, 1000, 500
            return result

    monkeypatch.setattr(ai_client, "_client", Paid())
    result = A03Real().run({"media_inventory": _inventory([ensure_fixtures()[0]]), "brief": {"name": "Cost"}})
    assert result.ok, result.error
    assert (result.cost_usd, result.prompt_tokens, result.completion_tokens) == (0.25, 1000, 500)


# ─── whole projects ───────────────────────────────────────────────────────


def test_project_without_sound_reaches_post_render_qc(db, tmp_path):
    clip = _clip(tmp_path / "p" / "02_Raw_Footage" / "mute.mp4", audio=None)
    project = _project_with_clips(db, tmp_path / "p", [clip])
    _run_to_render_qc(db, project.id)
    qc = _latest(db, project.id, WorkflowStage.POST_RENDER_QC)
    assert qc is not None, [(t.stage_name, t.status.value, t.error) for t in db.query(Task).all()]
    assert qc.status == TaskStatus.SUCCEEDED, qc.error


def test_multi_clip_render_contains_every_planned_shot(db, tmp_path):
    raw = tmp_path / "p" / "02_Raw_Footage"
    raw.mkdir(parents=True)
    clips = [shutil.copy(src, raw / Path(src).name) for src in ensure_fixtures()]
    project = _project_with_clips(db, tmp_path / "p", [str(c) for c in clips])
    _run_to_render_qc(db, project.id)
    plan = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.EDITING_PLAN).output_id).output_json
    planned = sum(s["out_point_seconds"] - s["in_point_seconds"] for s in plan["shots"])
    from app.render.dispatcher import main_renders

    render = main_renders(db.query(Render).filter(Render.project_id == project.id)).first()  # not the highlight or short
    assert {s["source_file_id"] for s in plan["shots"]} == {engine.compute_sha256(str(c)) for c in clips}  # every clip is in the edit
    assert render is not None and abs(render.duration_seconds - planned) < 0.5


def test_uncleared_footage_cannot_be_rendered_by_manual_dispatch(db, tmp_path):
    clip = _clip(tmp_path / "p" / "02_Raw_Footage" / "clip.mp4")
    project = _project_with_clips(db, tmp_path / "p", [clip], cleared=False)
    with pytest.raises(RenderDispatchError, match="rights"):
        dispatch_render(db, None, project, preset_name="youtube_16x9")


def test_post_render_qc_accepts_an_intentionally_silent_render(tmp_path):
    from app.render.mock_renderer import mock_render

    clip = _clip(tmp_path / "mute.mp4", audio=None)
    render = mock_render(source_clip_path=clip, output_dir=str(tmp_path), filename="o.mp4", preset_name="youtube_16x9")
    assert post_render_qc(render.file_path, "youtube_16x9")["qc_status"] == "FAIL"
    assert post_render_qc(render.file_path, "youtube_16x9", expect_silent=True)["qc_status"] != "FAIL"


# ─── workflow ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("decision", [ApprovalDecision.REQUEST_CHANGES, ApprovalDecision.REJECT])
def test_owner_can_turn_down_the_final_rights_review(db, tmp_path, decision):
    clip = _clip(tmp_path / "p" / "02_Raw_Footage" / "clip.mp4")
    project = _project_with_clips(db, tmp_path / "p", [clip])
    _drain(db)
    for approval_type, stage in (
        ("editing_plan", WorkflowStage.EDITING_PLAN), ("color_grade", WorkflowStage.COLOR), ("audio_mix", WorkflowStage.AUDIO),
    ):
        _decide(db, project.id, approval_type, stage)
        _drain(db)
    _decide(db, project.id, "final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW, decision)
    latest = _latest(db, project.id, WorkflowStage.FINAL_RIGHTS_REVIEW)
    expected = {TaskStatus.QUEUED, TaskStatus.PENDING} if decision == ApprovalDecision.REQUEST_CHANGES else {TaskStatus.REJECTED}
    assert latest.status in expected
