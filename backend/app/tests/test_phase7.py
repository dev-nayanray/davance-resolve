"""Phase 7: Agent 4's edit (A-roll, B-roll, multi-camera, highlight, short, missing shots, timelines), changes
that survive a rerun, Agents 5 and 6's correction and look, and comparing versions."""
from __future__ import annotations

import json
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from app.db.models import AgentOutput, Render
from app.editing.compare import compare_edits
from app.editing.edit import HIGHLIGHT_SECONDS, SHORT_MAX_SECONDS, build_edit
from app.grading import grade as grading
from app.media import speech
from app.tests.test_resolve_conform import stand_in  # noqa: F401 - the Resolve stand-in fixture
from app.workflow.stages import WorkflowStage

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed")

RATE = 16000


def _wav(path: Path, samples: np.ndarray) -> str:
    data = (np.clip(samples / (np.abs(samples).max() + 1e-9) * 0.6, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(data.tobytes())
    return str(path)


def _speech_like(seconds: float, seed: int = 7) -> np.ndarray:
    """Syllables: a voiced pitch with two formants, 0.1-0.3 s long, short gaps and pauses, over a quiet room."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    out = np.zeros(n)
    pos = 0
    while pos < n:
        syllable = int(rng.uniform(0.12, 0.3) * RATE)
        gap = int(rng.uniform(0.3, 0.6) * RATE) if rng.random() < 0.12 else int(rng.uniform(0.03, 0.12) * RATE)
        f0, f1, f2 = rng.uniform(100, 160), rng.uniform(300, 900), rng.uniform(900, 2500)
        t = np.arange(min(syllable, n - pos)) / RATE
        envelope = np.sin(np.pi * t / max(t[-1], 1e-6)) ** 2
        voiced = sum(np.sin(2 * np.pi * k * f0 * t) * (np.exp(-((k * f0 - f1) / 200) ** 2)
                                                       + 0.6 * np.exp(-((k * f0 - f2) / 300) ** 2)) for k in range(1, 30))
        out[pos:pos + len(t)] = voiced * envelope
        pos += syllable + gap
    return out / np.abs(out).max() + 0.05 * rng.normal(size=n)


def _clip(path: Path, seconds: float, *, video: str = "testsrc2=size=640x360:rate=30", vf: str = "",
          audio: str | None = None, tags: list | None = None) -> str:
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", video]
    if audio:
        cmd += ["-i", audio]
    cmd += ["-t", f"{seconds:g}"]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac", "-shortest"] if audio else ["-an"]
    cmd += (tags or []) + [str(path)]
    subprocess.run(cmd, check=True, timeout=120)
    return str(path)


def _tags(make: str, at: str) -> list:
    return ["-metadata", f"make={make}", "-metadata", "model=T1", "-metadata", f"creation_time={at}",
            "-movflags", "use_metadata_tags"]


@pytest.fixture(scope="module")
def footage(tmp_path_factory):
    d = tmp_path_factory.mktemp("p7")
    talk = _wav(d / "talk.wav", _speech_like(14))
    return {
        "interview": _clip(d / "interview.mp4", 14, audio=talk, tags=_tags("CamA", "2026-05-01T10:00:00Z")),
        "angle": _clip(d / "angle.mp4", 14, video="mandelbrot=size=640x360:rate=30", audio=talk,
                       tags=_tags("CamB", "2026-05-01T10:00:02Z")),
        "street": _clip(d / "street.mp4", 8, video="smptehdbars=size=640x360:rate=30", tags=_tags("CamA", "2026-05-01T11:00:00Z")),
        "harbour": _clip(d / "harbour.mp4", 8, video="mandelbrot=size=640x360:rate=30:start_x=-0.7",
                         tags=_tags("CamA", "2026-05-01T12:00:00Z")),
        "blue": _clip(d / "blue.mp4", 8, video="testsrc=size=640x360:rate=30",
                      vf="hflip,colorchannelmixer=rr=0.8:bb=1.0:gg=0.9,eq=brightness=-0.05",
                      tags=_tags("CamC", "2026-05-01T13:00:00Z")),
        "tone": _wav(d / "tone.wav", np.sin(2 * np.pi * 440 * np.arange(8 * RATE) / RATE)),
        "noise": _wav(d / "noise.wav", np.random.default_rng(1).normal(size=8 * RATE)),
        "talk": talk,
    }


# ─── speech: what makes a clip A-roll ─────────────────────────────────────


def test_speech_rule_tells_speech_from_tone_and_noise(footage):
    assert speech.detect(footage["talk"])["value"] is True
    for name in ("tone", "noise"):
        result = speech.detect(footage[name])
        assert result["value"] is False and result["detail"].startswith("no speech"), (name, result)
    silent = speech.detect(footage["street"], has_audio=False)
    assert silent["value"] is False and "no sound" in silent["detail"]


# ─── the edit, from media dicts ───────────────────────────────────────────


def _item(name: str, seconds: float, *, talks: bool = False, camera: str = "CamA", at: str | None = None,
          score: float = 0.7) -> dict:
    return {"sha256": name.ljust(64, "0")[:64], "file_path": f"/f/{name}.mp4", "duration_seconds": {"value": seconds},
            "speech": {"value": talks, "detail": "test"}, "best_shot_score": score, "quality": {"verdict": "keep"},
            "camera": {"camera": camera, "technical": {"recorded_at": {"value": at}}}}


def test_roles_cutaways_and_your_tag():
    media = [_item("talk", 40, talks=True, at="2026-05-01T10:00:00"), _item("b1", 10, at="2026-05-01T11:00:00"),
             _item("b2", 10, at="2026-05-01T12:00:00"), _item("b3", 10, at="2026-05-01T13:00:00")]
    edit = build_edit(media, None, {}, 60)
    roles = {c["file"]: c["role"] for c in edit["clips"]}
    assert roles == {"talk.mp4": "A-roll", "b1.mp4": "B-roll", "b2.mp4": "B-roll", "b3.mp4": "B-roll"}
    v1, v2 = edit["main"]["tracks"]["V1"], edit["main"]["tracks"]["V2"]
    assert any(e["file"] == "talk.mp4" for e in v1) and v2, "speech on V1, cutaways over it on V2"
    assert all(e["seconds"] >= 2.0 for e in v2)
    talk_spans = [(e["start"], e["start"] + e["seconds"]) for e in v1 if e["file"] == "talk.mp4"]
    assert all(any(a <= c["start"] and c["start"] + c["seconds"] <= b + 1e-6 for a, b in talk_spans) for c in v2)
    assert [e["file"] for e in edit["main"]["tracks"]["A1"]] == [e["file"] for e in v1]
    tagged = build_edit(media, None, {"b1".ljust(64, "0"): {"role": "A_ROLL"}}, 60)
    b1 = next(c for c in tagged["clips"] if c["file"] == "b1.mp4")
    assert b1["role"] == "A-roll" and b1["role_source"] == "your tag"
    left = build_edit(media, None, {"b2".ljust(64, "0"): {"role": "EXCLUDE", "note": "blurry"}}, 60)
    assert all(e["file"] != "b2.mp4" for t in left["main"]["tracks"].values() for e in t)
    assert left["left_out_by_you"][0]["reason"] == "left out by you: blurry"


def test_multicam_switches_between_angles_recorded_together():
    media = [_item("camA", 60, talks=True, camera="CamA", at="2026-05-01T10:00:00", score=0.6),
             _item("camB", 60, talks=True, camera="CamB", at="2026-05-01T10:00:03", score=0.9),
             _item("broll", 20, at="2026-05-01T11:00:00")]
    edit = build_edit(media, None, {}, 60)
    assert len(edit["multicam"]) == 1
    angles = {a["file"]: a["offset_seconds"] for a in edit["multicam"][0]["angles"]}
    assert angles == {"camA.mp4": 0.0, "camB.mp4": 3.0}
    assert "not by sound" in edit["multicam"][0]["sync"]
    used = {e["file"] for e in edit["main"]["tracks"]["V1"]}
    assert {"camA.mp4", "camB.mp4"} <= used, used
    angles_in_order = [e["file"] for e in edit["main"]["tracks"]["V1"] if e.get("multicam_group") is not None]
    assert all(a != b for a, b in zip(angles_in_order, angles_in_order[1:])), angles_in_order
    # The same moment is never shown twice: each angle's span follows on in recording time.
    times = [(e["in"] + (3.0 if e["file"] == "camB.mp4" else 0.0)) for e in edit["main"]["tracks"]["V1"]
             if e.get("multicam_group") is not None]
    assert times == sorted(times)


def test_missing_shots_highlight_and_short_say_when_footage_is_short():
    media = [_item("talk", 12, talks=True, at="2026-05-01T10:00:00"), _item("b1", 6, at="2026-05-01T11:00:00")]
    edit = build_edit(media, None, {}, 120)
    assert edit["missing_shots"], "18 s of footage cannot fill a 120 s plan"
    assert all(m.get("reason") for m in edit["missing_shots"])
    assert edit["highlight"]["seconds"] < HIGHLIGHT_SECONDS and "usable footage" in edit["highlight"]["note"]
    assert edit["short"]["aspect"] == "9:16" and edit["short"]["seconds"] <= SHORT_MAX_SECONDS


def test_highlight_is_about_two_minutes_when_there_is_footage():
    media = [_item(f"clip{i}", 30, talks=i == 0, at=f"2026-05-01T1{i}:00:00", score=0.5 + i / 40) for i in range(10)]
    edit = build_edit(media, None, {}, 300)
    assert HIGHLIGHT_SECONDS * 0.9 <= edit["highlight"]["seconds"] <= HIGHLIGHT_SECONDS + 0.01
    assert edit["short"]["seconds"] <= SHORT_MAX_SECONDS
    starts = [e["start"] for e in edit["highlight"]["tracks"]["V1"]]
    assert starts == sorted(starts)


def test_dissolves_only_where_there_is_media_for_them(tmp_path):
    from app.media.otio_export import export_edit_to_otio

    media = [_item("talk", 40, talks=True, at="2026-05-01T10:00:00"), _item("b1", 20, at="2026-05-01T11:00:00"),
             _item("b2", 20, at="2026-05-01T12:00:00")]
    edit = build_edit(media, None, {}, 60)
    assert edit["main"]["transitions"], edit["main"]["notes"]
    written = export_edit_to_otio(edit["main"], str(tmp_path / "main.otio"), "p_main_v1", fps=30.0)
    data = json.loads(Path(written["otio_path"]).read_text(encoding="utf-8"))
    kinds = [t["kind"] for t in data["tracks"]["children"]]
    assert kinds == ["Video", "Video", "Audio"]
    assert written["dissolves"] == sum(1 for c in data["tracks"]["children"][0]["children"]
                                       if c["OTIO_SCHEMA"].startswith("Transition"))
    assert written["dissolves"] == len(edit["main"]["transitions"])


# ─── the workflow: changes survive a rerun, versions compare ──────────────


def _auth(token):
    return {"Authorization": f"Bearer {token[0]}"}


def _project(db, tmp_path, footage, names, target=40):
    from app.tests.test_core_defects import _drain, _project_with_clips

    raw = tmp_path / "p" / "02_Raw_Footage"
    raw.mkdir(parents=True)
    paths = [str(shutil.copy(footage[k], raw / Path(footage[k]).name)) for k in names]
    project = _project_with_clips(db, tmp_path / "p", paths, name="Phase Seven", target_duration=target)
    _drain(db)
    return project


def test_a_change_survives_the_rerun_and_versions_compare(client, db, tmp_path, footage, owner_token, editor_token,
                                                          viewer_token):
    from app.tests.test_core_defects import _drain, _latest

    project = _project(db, tmp_path, footage, ["interview", "street", "harbour"])
    first = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.EDITING_PLAN).output_id).output_json
    roles = {c["file"]: c["role"] for c in first["editing_blueprint"]["edit"]["clips"]}
    assert roles["interview.mp4"] == "A-roll" and roles["street.mp4"] == "B-roll", roles
    page = client.get(f"/projects/{project.id}/edit", headers=_auth(viewer_token)).json()
    assert page["version"] == 1 and page["edit"]["main"]["tracks"]["V1"]
    street = next(c["sha256"] for c in page["clips"] if c["file_name"] == "street.mp4")
    url = f"/projects/{project.id}/edit/changes/{street}"
    assert client.put(url, json={"role": "A_ROLL"}, headers=_auth(viewer_token)).status_code == 403
    assert client.put(url, json={"panel": "nope"}, headers=_auth(editor_token)).status_code == 422
    assert client.put(url, json={"in_seconds": 5, "out_seconds": 2}, headers=_auth(editor_token)).status_code == 422
    assert client.put(url, json={"out_seconds": 99}, headers=_auth(editor_token)).status_code == 422
    assert client.put(url, json={"role": "A_ROLL", "note": "the guide talks here"}, headers=_auth(editor_token)).status_code == 200
    kept = client.put(url, json={"in_seconds": 1, "out_seconds": 7}, headers=_auth(editor_token)).json()["change"]
    assert kept["role"] == "A_ROLL" and kept["in_seconds"] == 1, "a later change keeps the earlier one"
    # The rerun is the owner's restart of the editing plan step.
    assert client.post(f"/projects/{project.id}/restart", json={"stage": int(WorkflowStage.EDITING_PLAN), "reason": "x"},
                       headers=_auth(editor_token)).status_code == 403
    assert client.post(f"/projects/{project.id}/restart", json={"stage": int(WorkflowStage.EDITING_PLAN),
                                                               "reason": "apply my edit changes"},
                       headers=_auth(owner_token)).status_code == 200
    _drain(db)
    page = client.get(f"/projects/{project.id}/edit", headers=_auth(viewer_token)).json()
    assert page["version"] == 2
    clip = next(c for c in page["edit"]["clips"] if c["file"] == "street.mp4")
    assert clip["role"] == "A-roll" and clip["role_source"] == "your tag" and clip["range"] == [1.0, 7.0]
    assert street in page["edit"]["overrides_applied"]
    for event in page["edit"]["main"]["tracks"]["V1"] + page["edit"]["main"]["tracks"]["V2"]:
        if event["file"] == "street.mp4":
            assert 1.0 - 1e-6 <= event["in"] and event["out"] <= 7.0 + 1e-6
    diff = client.get(f"/projects/{project.id}/edit/compare", params={"a": 1, "b": 2}, headers=_auth(viewer_token)).json()
    assert [r["file"] for r in diff["edit"]["role_changes"]] == ["street.mp4"]
    assert diff["edit"]["role_changes"][0]["before"] == "B-roll" and diff["edit"]["changes_after"] == [street]
    assert client.get(f"/projects/{project.id}/edit/compare", params={"a": 1, "b": 9}, headers=_auth(viewer_token)).status_code == 404
    # Taking the change back; the history stays.
    assert client.delete(url, headers=_auth(editor_token)).json()["change"] is None
    assert client.delete(url, headers=_auth(editor_token)).status_code == 404
    assert street not in client.get(f"/projects/{project.id}/edit", headers=_auth(viewer_token)).json()["changes"]


def test_compare_counts_added_removed_trimmed_and_moved():
    def edit(v1, clips):
        return {"main": {"tracks": {"V1": v1, "V2": []}, "seconds": sum(e["seconds"] for e in v1)},
                "clips": clips, "sections": [{"id": "s1", "seconds": 5}]}
    ev = lambda sha, sec, section="s1": {"source_file_id": sha, "file": sha, "seconds": sec, "section": section}  # noqa: E731
    a = edit([ev("x", 4), ev("y", 4)], [{"source_file_id": "x", "role": "B-roll"}])
    b = edit([ev("x", 2, "s2"), ev("z", 4)], [{"source_file_id": "x", "role": "A-roll", "role_source": "your tag"}])
    diff = compare_edits(a, b)
    assert [r["file"] for r in diff["added"]] == ["z"] and [r["file"] for r in diff["removed"]] == ["y"]
    assert diff["trimmed"][0]["seconds_before"] == 4 and diff["trimmed"][0]["seconds_after"] == 2
    assert diff["moved"][0]["sections_after"] == ["s2"] and diff["role_changes"][0]["after"] == "A-roll"
    assert compare_edits(a, a)["same"] is True


# ─── Resolve: versioned timelines, nothing overwritten ────────────────────


def test_each_run_makes_new_timelines_in_resolve_and_keeps_the_old(db, tmp_path, footage, stand_in):  # noqa: F811
    from app.agents.input_builder import build_agent_input
    from app.db.base import SessionLocal
    from app.db.models import Task
    from app.tests.test_resolve_conform import AdapterClient, _resolve_settings
    from app.workflow.execution import _execute_resolve_timeline

    project = _project(db, tmp_path, footage, ["interview", "angle", "street", "harbour"], target=30)
    plan_task = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN)).first()
    resolve, adapter = stand_in
    client = AdapterClient(adapter)
    task = Task(id="11111111-1111-1111-1111-111111111111", project_id=project.id, stage=int(WorkflowStage.RESOLVE_TIMELINE),
                stage_name="RESOLVE_TIMELINE", agent_id="A01", idempotency_key="p7-timeline-1", input_version="1")
    db.add(task)
    db.commit()
    data = build_agent_input(db, plan_task)  # brief and media
    data["editing_plan"] = db.get(AgentOutput, plan_task.output_id).output_json
    data["resolve_project_root"] = str(tmp_path / "resolve")
    with _resolve_settings():
        first = _execute_resolve_timeline(db, task, data, session_factory=SessionLocal, controller_client=client)
    assert first.ok, first.error
    report = first.output_json["final_report"]
    names = {t["kind"]: t["name"] for t in report["timelines"]}
    assert names["main"] == f"{project.slug}_main_v1" and report["timeline_name"] == names["main"]
    opened = resolve.GetProjectManager().GetCurrentProject()
    main = next(opened.GetTimelineByIndex(i) for i in range(1, opened.GetTimelineCount() + 1)
                if opened.GetTimelineByIndex(i).GetName() == names["main"])
    assert main.GetTrackCount("video") >= 1 and len(main.GetItemListInTrack("video", 1)) >= 1
    if "short" in names:
        short = next(opened.GetTimelineByIndex(i) for i in range(1, opened.GetTimelineCount() + 1)
                     if opened.GetTimelineByIndex(i).GetName() == names["short"])
        assert short.GetSetting("timelineResolutionHeight") == "1920"
    task.output_id = plan_task.output_id  # the first run is stored: the next one is version 2
    second = Task(id="22222222-2222-2222-2222-222222222222", project_id=project.id, stage=int(WorkflowStage.RESOLVE_TIMELINE),
                  stage_name="RESOLVE_TIMELINE", agent_id="A01", idempotency_key="p7-timeline-2", input_version="2")
    db.add(second)
    db.commit()
    with _resolve_settings():
        again = _execute_resolve_timeline(db, second, data, session_factory=SessionLocal, controller_client=client)
    assert again.ok, again.error
    assert again.output_json["final_report"]["version"] == 2
    all_names = {opened.GetTimelineByIndex(i).GetName() for i in range(1, opened.GetTimelineCount() + 1)}
    assert {names["main"], f"{project.slug}_main_v2"} <= all_names, "version 1 is still there, untouched"


def test_render_step_makes_and_checks_the_highlight_and_short(db, tmp_path, footage):
    from app.render.dispatcher import render_kind
    from app.tests.test_core_defects import _decide, _drain, _latest

    project = _project(db, tmp_path, footage, ["interview", "street", "harbour"], target=20)
    _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN)
    _drain(db)
    _decide(db, project.id, "color_grade", WorkflowStage.COLOR)
    _drain(db)
    _decide(db, project.id, "audio_mix", WorkflowStage.AUDIO)
    _drain(db)
    _decide(db, project.id, "final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW)
    _drain(db)
    render_task = _latest(db, project.id, WorkflowStage.RENDER)
    assert render_task is not None and render_task.output_id, render_task and render_task.error
    report = db.get(AgentOutput, render_task.output_id).output_json["final_report"]
    cuts = {c["kind"]: c for c in report["cuts"]}
    assert cuts["highlight"]["status"] == "COMPLETED" and cuts["highlight"]["qc_status"] in {"PASS", "PASS_WITH_WARNINGS"}
    assert (cuts["short"]["width"], cuts["short"]["height"]) == (1080, 1920)
    renders = {render_kind(r): r for r in db.query(Render).filter(Render.project_id == project.id)}
    assert set(renders) == {"main", "highlight", "short"}
    assert renders["short"].qc_status is not None
    # Delivery and QC still use the main render, and the final approval is the owner's.
    qc = _latest(db, project.id, WorkflowStage.POST_RENDER_QC)
    assert db.get(AgentOutput, qc.output_id).output_json["render_metadata"]["file_path"] == renders["main"].file_path
    assert _latest(db, project.id, WorkflowStage.FINAL_RENDER_APPROVAL).status.value == "WAITING_APPROVAL"


# ─── Agents 5 and 6: correction, matching, look ───────────────────────────


def test_blue_cast_is_corrected_and_checked_on_the_frames(footage):
    frames = grading.rgb_frames(footage["blue"], 8.0)
    assert len(frames) == len(grading.SAMPLE_POINTS)
    before = grading.measure(frames)
    assert before["b_g"] > 1.05 or before["r_g"] < 0.95, before
    fix = grading.correction(before, frames)
    assert fix.cdl["slope"][2] < fix.cdl["slope"][1] or fix.cdl["slope"][0] > fix.cdl["slope"][1]
    qc = grading.check(before, frames, fix.cdl, grading.TARGET_LUMA)
    assert qc["passed"], qc
    assert qc["after"]["balance"] < before["balance"]


def test_a_correction_that_cannot_reach_the_target_fails_its_check():
    rng = np.random.default_rng(3)
    very_dark = [rng.uniform(0.0, 0.25, (90, 160, 3)).astype(np.float32)]
    before = grading.measure(very_dark)
    fix = grading.correction(before, very_dark)
    assert fix.at_limit and fix.cdl["slope"][1] == grading.EXPOSURE_LIMITS[1]
    qc = grading.check(before, very_dark, fix.cdl, grading.TARGET_LUMA)
    assert not qc["passed"] and any("not near the target" in p for p in qc["problems"])


def test_cdl_math_matches_the_asc_formula():
    pixel = np.array([[[0.5, 0.4, 0.3]]], dtype=np.float32)
    out = grading.apply_cdl(pixel, {"slope": [1.2, 1.0, 0.8], "offset": [0.0, 0.1, 0.0], "power": [1.0, 2.0, 1.0],
                                    "saturation": 1.0})
    assert np.allclose(out[0, 0], [0.6, 0.25, 0.24], atol=1e-6)


def test_grade_matches_cameras_and_plans_the_nodes():
    rng = np.random.default_rng(5)
    base = rng.uniform(0.1, 0.9, (90, 160, 3)).astype(np.float32)
    clips = [{"source_file_id": "a", "file": "a.mp4", "camera": "CamA", "frames": [base * 0.9], "log_lut": None},
             {"source_file_id": "b", "file": "b.mp4", "camera": "CamB", "frames": [base * 0.6], "log_lut": "Sony-SLog3"}]
    plan = grading.build_grade(clips, look="warm_documentary", look_lut="Documentary-Natural", reference_camera="CamA")
    cams = {c["camera"]: c for c in plan["cameras"]}
    assert cams["CamA"]["reference"] and cams["CamB"]["matched"], cams
    b = next(r for r in plan["clips"] if r["file"] == "b.mp4")
    assert [n["index"] for n in b["nodes"]] == [1, 2, 3] and b["nodes"][0]["lut"] == "Sony-SLog3"
    assert b["nodes"][1]["cdl"]["slope"] == list(grading.LOOKS["warm_documentary"]["slope"])
    natural = grading.build_grade(clips[:1])
    assert [n["index"] for n in natural["clips"][0]["nodes"]] == [1]


def test_look_nodes_apply_when_the_clip_has_them_and_are_a_manual_step_when_not(tmp_path, stand_in):  # noqa: F811
    resolve, adapter = stand_in
    clip = tmp_path / "c.mp4"
    _clip(clip, 2)
    base = {"project_name": "Look", "expected_project_name": "Look", "name": "Look"}
    assert adapter.execute("l1", "create_project", {**base, "settings": {"timelineFrameRate": "30"}}).ok
    made = adapter.execute("l2", "create_timeline_from_clips", {**base, "timeline_name": "look_tl", "clip_paths": [str(clip)]})
    assert made.ok, made.error
    timeline = resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
    base = {**base, "timeline_name": "look_tl"}
    grade = {"source_path": str(clip), "cdl": {"slope": [1.1, 1.0, 0.9]},
             "nodes": [{"index": 2, "name": "Look: Warm", "cdl": {"slope": [1.04, 1.0, 0.95], "saturation": 1.05}}]}
    short = adapter.execute("g1", "apply_grade", {**base, "grades": [grade]})
    assert not short.ok and short.error.startswith("unsupported:")
    assert "add serial node 2 (Look: Warm)" in short.value["manual_steps"][0]
    item = timeline.GetItemListInTrack("video", 1)[0]
    assert item.cdl["Slope"] == "1.1 1 0.9", "node 1 is still applied"
    item.nodes = 2  # the owner added a node by hand
    done = adapter.execute("g2", "apply_grade", {**base, "grades": [grade]})
    assert done.ok, done.error
    assert item.cdls[2]["Slope"] == "1.04 1 0.95" and done.value["applied"][0]["nodes"] == [2]


def test_colour_step_uses_the_look_you_chose(client, db, tmp_path, footage, owner_token, viewer_token):
    from app.tests.test_core_defects import _decide, _drain, _latest

    project = _project(db, tmp_path, footage, ["interview", "blue"], target=12)
    assert client.put(f"/projects/{project.id}/edit/look", json={"look": "cool"}, headers=_auth(viewer_token)).status_code == 403
    assert client.put(f"/projects/{project.id}/edit/look", json={"look": "cool", "look_lut": "../x.cube"},
                      headers=_auth(owner_token)).status_code == 422
    assert client.put(f"/projects/{project.id}/edit/look", json={"look": "cool"}, headers=_auth(owner_token)).status_code == 200
    _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN)
    _drain(db)
    colour = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.COLOR).output_id).output_json
    grade = colour["color_correction_plan"]["grade"]
    assert grade["look"] == "cool" and {c["camera"] for c in grade["cameras"]} == {"CamA T1", "CamC T1"}
    assert grade["reference_camera"] == "CamA T1", "the camera with the A-roll"
    blue = next(r for r in grade["clips"] if r["file"] == "blue.mp4")
    assert blue["qc"]["passed"], blue["qc"]
    assert [n["index"] for n in blue["nodes"]] == [1, 2]
    page = client.get(f"/projects/{project.id}/edit", headers=_auth(viewer_token)).json()
    assert page["grade"]["look"] == "cool" and page["look"]["current"] == "cool"


def test_white_balance_never_pushes_highlights_into_clipping():
    """A scene that is mostly one colour: grey world asks for a big change; the correction eases off rather than clip."""
    rng = np.random.default_rng(9)
    green = np.stack([rng.uniform(0.2, 0.5, (90, 160)), rng.uniform(0.6, 0.97, (90, 160)), rng.uniform(0.3, 0.9, (90, 160))], axis=-1)
    frames = [green.astype(np.float32)]
    before = grading.measure(frames)
    fix = grading.correction(before, frames)
    qc = grading.check(before, frames, fix.cdl, grading.TARGET_LUMA)
    assert qc["after"]["clipped"] <= before["clipped"] + grading.QC["clipping_increase"]
    assert any("limited" in note or "eased" in note for note in fix.at_limit), fix.at_limit
    assert not qc["passed"], "a cast that is left is reported, for the owner to look at"
