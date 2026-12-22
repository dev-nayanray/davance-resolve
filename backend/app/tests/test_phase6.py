"""Phase 6: Agent 1's production plan, Agent 2's camera data and proxies, Agent 3's measured shot check, the
editing plan leaving out bad clips, and the owner's labels compared with Agent 3."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app.agents.a02_real import A02Real, proxy_name
from app.agents.a03_real import A03Real
from app.db.models import AgentOutput, ShotLabel
from app.media import camera, vision
from app.planning.production import build_plan
from app.routers.shots import agreement
from app.workflow.stages import WorkflowStage

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed")

SRC = "testsrc2=size=960x540:rate=30"


def _make(path: Path, source: str, vf: str = "", seconds: float = 4.0, extra: list | None = None) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", source, "-t", str(seconds)]
    if vf:
        cmd += ["-vf", vf]
    cmd += (extra or []) + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True, timeout=120)
    return str(path)


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    d = tmp_path_factory.mktemp("p6clips")
    made = {
        "good": _make(d / "good.mp4", SRC),
        "black": _make(d / "black.mp4", "color=c=0x060606:size=960x540:rate=30", "noise=alls=4:allf=t"),
        "blurred": _make(d / "blurred.mp4", "mandelbrot=size=960x540:rate=30:start_x=-1.2:start_scale=1", "boxblur=8:2"),
        "dark": _make(d / "dark.mp4", "mandelbrot=size=960x540:rate=30", "lutyuv=y=val*0.3"),
        "bright": _make(d / "bright.mp4", "mandelbrot=size=960x540:rate=30:start_x=-0.75:start_y=0.1:start_scale=0.5",
                        "lutyuv=y='clip(val*2.2+60,0,255)'"),
        "shaky": _make(d / "shaky.mp4", "mandelbrot=size=1160x700:rate=30:start_scale=2",
                       "crop=960:540:x='100+50*(random(1)-0.5)':y='80+50*(random(2)-0.5)'"),
        "pan": _make(d / "pan.mp4", "smptehdbars=size=1500x540:rate=30", "noise=alls=20:allf=t,crop=960:540:x='n*3':y=0"),
    }
    made["copy"] = str(d / "good_copy.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", made["good"], "-vf", "scale=640:360", "-c:v", "libx264", "-crf", "30",
                    made["copy"]], check=True, timeout=120)
    return made


# ─── Agent 3: measured quality ────────────────────────────────────────────


@pytest.mark.parametrize("name,expected,reason", [
    ("good", "keep", None),
    ("pan", "keep", None),  # a smooth pan moves, but does not shake
    ("black", "reject", "black"),
    ("blurred", "reject", "blurred"),
    ("shaky", "reject", "shaky"),
    ("dark", "check", "under-exposed"),
    ("bright", "check", "over-exposed"),
])
def test_each_test_clip_gets_the_right_verdict(clips, name, expected, reason):
    measured = vision.analyse_clip(clips[name], 4.0)
    result = vision.verdict(measured, 4.0)
    assert result["verdict"] == expected, (measured, result)
    if reason:
        assert any(reason in r for r in result["reasons"]), result["reasons"]


def test_dark_but_sharp_footage_is_not_called_soft(clips):
    measured = vision.analyse_clip(clips["dark"], 4.0)
    assert measured["sharpness"] > vision.THRESHOLDS["blur_check"]


def test_score_is_reproducible_from_the_measures(clips):
    a = vision.analyse_clip(clips["good"], 4.0)
    b = vision.analyse_clip(clips["good"], 4.0)
    assert vision.verdict(a, 4.0) == vision.verdict(b, 4.0)
    assert vision.verdict(a, 4.0)["score"] > vision.verdict(vision.analyse_clip(clips["blurred"], 4.0), 4.0)["score"]


def test_near_duplicate_keeps_the_better_file(clips):
    items = []
    for key in ("good", "copy", "pan"):
        m = vision.analyse_clip(clips[key], 4.0)
        px = 640 * 360 if key == "copy" else 960 * 540
        items.append({"key": key, "name": key, "hashes": m["hashes"], "quality": vision.verdict(m, 4.0), "pixels": px})
    vision.mark_near_duplicates(items)
    by = {i["key"]: i for i in items}
    assert by["copy"].get("near_duplicate_of") == "good"
    assert not by["good"].get("near_duplicate_of") and not by["pan"].get("near_duplicate_of")
    assert any("near-duplicate of good" in r for r in by["copy"]["quality"]["reasons"])


# ─── Agent 2: camera, metadata, proxies ───────────────────────────────────


def test_camera_and_technical_fields_come_from_the_file(tmp_path):
    tagged = _make(tmp_path / "tagged.mp4", SRC, "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709", seconds=1, extra=[
        "-metadata", "make=TestCam", "-metadata", "model=X100", "-movflags", "use_metadata_tags", "-timecode", "01:02:03:04"])
    plain = _make(tmp_path / "plain.mp4", SRC, seconds=1)
    info = camera.describe_file(tagged)
    tech = info["technical"]
    assert info["camera"] == "TestCam X100" and info["profile"] == "Rec.709 (standard)"
    assert tech["codec"]["value"].startswith("h264") and tech["bit_depth"]["value"] == 8 and tech["chroma"]["value"] == "4:2:0"
    assert tech["timecode"]["value"] == "01:02:03:04" and tech["color_transfer"]["value"] == "bt709"
    assert all(v["source"] == "ffprobe" for v in tech.values())
    bare = camera.describe_file(plain)
    assert bare["camera"] is None and bare["profile"] == "unknown"  # never guessed
    assert bare["technical"]["timecode"]["value"] is None and "not in the file" in bare["technical"]["timecode"]["detail"]


def _files(paths):
    from app.media import engine
    return [{"file_path": p, "sha256": engine.compute_sha256(p)} for p in paths]


def test_media_scan_makes_proxies_once_and_leaves_originals_alone(tmp_path, clips):
    from app.media import engine
    root = tmp_path / "proj"
    engine.init_project_folders(str(root))
    original = shutil.copy(clips["good"], root / "02_Raw_Footage" / "good.mp4")
    before = (os.path.getsize(original), os.stat(original).st_mtime_ns, engine.compute_sha256(original))
    data = {"stage_name": "MEDIA_SCAN", "files": _files([str(original)]),
            "folder_paths": {"08_Proxy_Media": str(root / "08_Proxy_Media")}}
    out = A02Real().produce_output(data)
    item = out["media_inventory"][0]
    proxy = item["proxy_path"]
    assert proxy == str(root / "08_Proxy_Media" / proxy_name(item["sha256"], original)) and os.path.getsize(proxy) > 0
    assert item["camera"]["technical"]["codec"]["value"].startswith("h264")
    made_at = os.stat(proxy).st_mtime_ns
    A02Real().produce_output(data)
    assert os.stat(proxy).st_mtime_ns == made_at, "the second run must reuse the proxy"
    assert (os.path.getsize(original), os.stat(original).st_mtime_ns, engine.compute_sha256(original)) == before
    assert not [f for f in os.listdir(root / "08_Proxy_Media") if f.endswith(".part.mp4")]


def test_footage_analysis_rejects_bad_clips_and_the_editing_plan_leaves_them_out(tmp_path, clips):
    paths = [clips[k] for k in ("good", "black", "blurred", "copy", "pan")]
    out = A02Real().produce_output({"stage_name": "FOOTAGE_ANALYSIS", "files": _files(paths)})
    by = {os.path.basename(i["file_path"]): i for i in out["media_inventory"]}
    assert by["black.mp4"]["quality"]["verdict"] == "reject" and by["blurred.mp4"]["quality"]["verdict"] == "reject"
    assert by["good_copy.mp4"]["near_duplicate_of"] == by["good.mp4"]["sha256"]
    for item in out["media_inventory"]:
        assert item["best_shot_score"] == item["quality"]["score"]
        assert item["quality"]["measures"]["source"] == "opencv"
    assert "1 rejected" not in out["summary"] and "2 rejected" in out["summary"]
    assert any("rejected black.mp4" in w for w in out["warnings"])

    plan = A03Real().produce_output({"media_inventory": out["media_inventory"], "brief": {"name": "P6"}})
    used = {s["source_file_id"] for s in plan["shots"]}
    assert used == {by["good.mp4"]["sha256"], by["pan.mp4"]["sha256"]}
    left = {x["file"]: x["reason"] for x in plan["editing_blueprint"]["left_out"]}
    assert set(left) == {"black.mp4", "blurred.mp4", "good_copy.mp4"}
    assert "black" in left["black.mp4"] and "near-duplicate" in left["good_copy.mp4"]


def test_mock_ai_no_longer_invents_a_best_shot_score():
    from app.ai.client import MockLLMProvider
    out = MockLLMProvider()._mock_a02({"files": [{"file_path": "clip_a.mp4", "sha256": "a" * 64}]})
    assert out["media_inventory"][0]["best_shot_score"] is None


# ─── Agent 1: production plan ─────────────────────────────────────────────

RESEARCH = {
    "report_id": 7, "version": 2, "rule": "Use facts as facts.", "credits": ["Notes A, Pub A, CC BY 4.0"],
    "facts": [{"id": "c1", "text": "Sendai was founded in 1600 by Date Masamune.", "topic": "history", "check": "SUPPORTED", "sources": ["Notes A", "Notes B"]},
              {"id": "c6", "text": "Serows live in the forests west of Sendai.", "topic": "nature", "check": "SINGLE_SOURCE", "sources": ["Notes B"]}],
    "interpretations": [{"id": "c2", "text": "Scholars believe the avenues were planned for shade.", "topic": "history", "check": "SINGLE_SOURCE", "sources": ["Notes A"]}],
    "legends": [{"id": "c4", "text": "A white dragon guards the river.", "topic": "nature", "check": "SINGLE_SOURCE", "sources": ["Notes A"]}],
    "disputed": [{"id": "c5", "text": "The founding date is disputed.", "topic": "history", "check": "SINGLE_SOURCE", "sources": ["Notes A"]}],
}


def test_plan_from_brief_and_approved_research():
    plan = build_plan({"name": "Sendai", "type": "documentary", "target_duration": 120}, RESEARCH)
    assert {"direction", "script", "storyboard", "schedule"} <= set(plan)
    assert plan["direction"]["research_report"] == {"report_id": 7, "version": 2}
    lines = [line for s in plan["script"]["sections"] for line in s["lines"]]
    assert {line["finding"] for line in lines} >= {"c1", "c2", "c4", "c5", "c6"}  # every line names its finding
    legend = next(line for line in lines if line["finding"] == "c4")
    assert legend["kind"] == "legend" and "tradition" in legend["text"]
    assert next(line for line in lines if line["finding"] == "c5")["text"].startswith("Not everyone agrees")
    assert abs(sum(s["seconds"] for s in plan["script"]["sections"]) - 120) < 1
    assert len(plan["storyboard"]) == len(plan["script"]["sections"])
    approvals = [s["name"] for s in plan["schedule"] if s["your_approval"]]
    assert "Final render approval" in approvals and "Publish approval" in approvals
    assert plan["script"]["credits"] == ["Notes A, Pub A, CC BY 4.0"] and not plan["warnings"]
    said = [line["finding"] for line in lines]
    assert len(said) == len(set(said)), "each finding is said once (the hook's fact leaves its section)"
    names = [s["name"] for s in plan["schedule"]]
    assert "SEO" in names and "Pre-render QC" in names and "Post-render QC" in names


def test_plan_without_research_states_no_facts():
    plan = build_plan({"name": "Sendai", "type": "documentary", "target_duration": 60}, None)
    assert all(not s["lines"] for s in plan["script"]["sections"])
    assert plan["warnings"] and "No approved research" in plan["warnings"][0]


# ─── workflow: data passes between agents ─────────────────────────────────


def test_workflow_passes_plan_camera_and_verdicts_to_the_editing_plan(db, tmp_path, clips):
    from app.tests.test_core_defects import _drain, _latest, _project_with_clips

    raw = tmp_path / "p" / "02_Raw_Footage"
    raw.mkdir(parents=True)
    paths = [shutil.copy(clips[k], raw / Path(clips[k]).name) for k in ("good", "black", "pan")]
    project = _project_with_clips(db, tmp_path / "p", [str(p) for p in paths])
    _drain(db)
    intake = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.PROJECT_INTAKE).output_id).output_json
    assert intake["production_plan"]["storyboard"]
    scan = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.MEDIA_SCAN).output_id).output_json
    assert all(i.get("proxy_path") for i in scan["media_inventory"])
    analysis_task = _latest(db, project.id, WorkflowStage.FOOTAGE_ANALYSIS)
    analysis = db.get(AgentOutput, analysis_task.output_id).output_json
    assert all(i["camera"] and i["quality"]["measures"]["read_from"] == "proxy" for i in analysis["media_inventory"])
    plan = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.EDITING_PLAN).output_id).output_json
    assert [x["file"] for x in plan["editing_blueprint"]["left_out"]] == ["black.mp4"]
    assert len(plan["shots"]) == 2


# ─── your labels ──────────────────────────────────────────────────────────


def test_agreement_counts():
    pairs = [{"verdict": "keep", "label": "GOOD"}, {"verdict": "keep", "label": "BAD"}, {"verdict": "reject", "label": "BAD"},
             {"verdict": "reject", "label": "GOOD"}, {"verdict": "reject", "label": "BAD"}, {"verdict": "check", "label": "GOOD"}]
    report = agreement(pairs)
    assert report["labelled"] == 6 and report["decided_by_agent"] == 5 and report["agreed"] == 3 and report["agreement"] == 0.6
    assert len(report["kept_but_you_said_bad"]) == 1 and len(report["rejected_but_you_said_good"]) == 1 and len(report["check"]) == 1


def test_labels_through_the_api(client, db, tmp_path, clips, owner_token, editor_token, viewer_token):
    from app.tests.test_core_defects import _drain, _project_with_clips

    raw = tmp_path / "p" / "02_Raw_Footage"
    raw.mkdir(parents=True)
    paths = [shutil.copy(clips[k], raw / Path(clips[k]).name) for k in ("good", "black")]
    project = _project_with_clips(db, tmp_path / "p", [str(p) for p in paths])
    _drain(db)
    auth = lambda t: {"Authorization": f"Bearer {t[0]}"}  # noqa: E731
    shots = client.get(f"/projects/{project.id}/shots", headers=auth(viewer_token)).json()
    by = {s["file_name"]: s for s in shots["shots"]}
    assert by["black.mp4"]["verdict"] == "reject" and by["good.mp4"]["verdict"] == "keep", (by["good.mp4"]["reasons"], by["good.mp4"]["measures"])
    assert by["good.mp4"]["frame_url"].startswith("/media/preview?")
    good, black = by["good.mp4"]["sha256"], by["black.mp4"]["sha256"]
    url = f"/projects/{project.id}/shots/{{}}/label"
    assert client.post(url.format(good), json={"label": "GOOD"}, headers=auth(viewer_token)).status_code == 403
    assert client.post(url.format(good), json={"label": "BAD", "note": "boring"}, headers=auth(editor_token)).json()["label"] == "BAD"
    assert client.post(url.format(good), json={"label": "GOOD"}, headers=auth(owner_token)).json()["label"] == "GOOD"
    assert client.post(url.format(black), json={"label": "BAD"}, headers=auth(owner_token)).status_code == 200
    assert client.post(url.format("f" * 64), json={"label": "BAD"}, headers=auth(owner_token)).status_code == 404
    report = client.get(f"/projects/{project.id}/shots", headers=auth(owner_token)).json()["agreement"]
    assert report["labelled"] == 2 and report["agreement"] == 1.0
    assert db.query(ShotLabel).filter_by(project_id=project.id, sha256=good).count() == 2  # history kept
    assert client.post(url.format(black), json={"label": None}, headers=auth(owner_token)).json()["label"] is None
    overall = client.get("/shots/agreement", headers=auth(owner_token)).json()
    assert overall["labelled"] == 1 and overall["target"] == 100


def test_editing_plan_says_why_it_left_out_a_duplicate_found_earlier():
    """A clip the media scan already marked as a copy is listed in left_out, not dropped without a word."""
    def item(name, sha, **extra):
        return {"file_path": f"/p/02_Raw_Footage/{name}", "sha256": sha, "duration_seconds": {"value": 6.0},
                "width": {"value": 1920}, "quality": {"verdict": "keep"}, "best_shot_score": 0.9, **extra}
    media = [item("a.mp4", "a" * 64), item("b.mp4", "b" * 64),
             item("a_copy.mp4", "c" * 64, duplicate_of={"value": "/p/02_Raw_Footage/a.mp4", "source": "phash"})]
    plan = A03Real().produce_output({"media_inventory": media, "brief": {"name": "P6"}})
    assert {s["source_file_id"] for s in plan["shots"]} == {"a" * 64, "b" * 64}
    assert plan["editing_blueprint"]["left_out"] == [{"source_file_id": "c" * 64, "file": "a_copy.mp4", "reason": "duplicate of a.mp4"}]


def test_plan_page_uses_research_approved_after_step_1(client, db, tmp_path, clips, owner_token, viewer_token):
    """Step 1 runs as soon as a project is made, so research is always approved later; the plan must still use it."""
    from app.research import report as reports
    from app.tests.test_core_defects import _drain, _project_with_clips

    raw = tmp_path / "p" / "02_Raw_Footage"
    raw.mkdir(parents=True)
    project = _project_with_clips(db, tmp_path / "p", [str(shutil.copy(clips["good"], raw / "good.mp4"))])
    _drain(db)
    auth = lambda t: {"Authorization": f"Bearer {t[0]}"}  # noqa: E731
    before = client.get(f"/projects/{project.id}/plan", headers=auth(viewer_token)).json()
    assert before["plan"]["direction"]["research_report"] is None and before["stored_research_version"] is None
    assert "No approved research" in before["plan"]["warnings"][0]

    sid = client.post(f"/projects/{project.id}/research/sources", headers=auth(owner_token), json={
        "name": "Notes H", "reference": "https://example.org/h", "publisher": "Pub H", "license_type": "CC0-1.0",
        "text": "The test harbour was built in 1850 by the town council."}).json()["id"]
    rid = client.post(f"/projects/{project.id}/research/reports", json={"topic": "Harbour", "source_ids": [sid]},
                      headers=auth(owner_token)).json()["id"]
    while reports.run_next(db, "test-worker") is not None:
        pass
    pending = client.get(f"/projects/{project.id}/plan", headers=auth(viewer_token)).json()
    assert pending["plan"]["direction"]["research_report"] is None  # a report waiting for the owner is not used

    client.post(f"/projects/{project.id}/research/reports/{rid}/decision", json={"decision": "APPROVED"}, headers=auth(owner_token))
    after = client.get(f"/projects/{project.id}/plan", headers=auth(viewer_token)).json()
    assert after["plan"]["direction"]["research_report"]["report_id"] == rid
    assert after["stored_research_version"] is None  # what step 1 stored is unchanged
    lines = [line for s in after["plan"]["script"]["sections"] for line in s["lines"]]
    assert any("1850" in line["text"] and line["finding"] for line in lines) and not after["plan"]["warnings"]
