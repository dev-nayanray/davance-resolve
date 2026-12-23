"""Phase 11: the whole studio, end to end.

A documentary (a stand-in for the Sendai nature documentary, made of generated clips) and a photo project (generated
photos) go from brief to approved delivery in all four modes, alone and at the same time. Everything a person does is
done through the API, as the owner would in the dashboard: create the project, add the footage and the licences,
start held steps, decide at every gate. Only the worker is called directly, as the worker process would.

Every approval here is a test approval in a throwaway test database.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.db.models import AgentOutput, Approval, Project, Task
from app.tests._fixtures import ensure_fixtures
from app.tests.test_phase10 import _portrait, _scene, _write
from app.workflow import machine
from app.workflow.modes import CREATIVE_GATES, OWNER_ONLY_GATES, needs_owner_look
from app.workflow.stages import APPROVAL_GATES, STAGE_AGENTS, WorkflowStage, pipeline_stages
from app.workflow.states import TaskStatus
from scripts.worker_loop import run_worker_once

pytestmark = pytest.mark.integration
MODES = ("AUTO", "MANUAL", "HYBRID", "CUSTOM")
AUTOMATIC = "Approved automatically (AUTO mode)"
# CUSTOM: one agent waits for the owner to start it, one may pass its creative gate by itself, the rest are HYBRID.
CUSTOM_AGENTS = {"video": {"agent-04": "MANUAL", "agent-05": "AUTO"},
                 "photo": {"agent-15": "MANUAL", "agent-17": "AUTO"}}
CUSTOM_AUTO_GATES = {"video": {"COLOR_APPROVAL"}, "photo": {"PHOTO_EDIT_APPROVAL"}}


def _sha(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


# ─── Projects, made the way a person makes them ────────────────────────────


def _documentary_footage(root: Path) -> List[str]:
    """Three generated clips with sound, named as a nature documentary's footage would be."""
    clip_a, clip_b, clip_c = ensure_fixtures()
    raw = root / "02_Raw_Footage"
    raw.mkdir(parents=True, exist_ok=True)
    paths = []
    for source, name in ((clip_a, "interview_ranger.mp4"), (clip_b, "forest_morning.mp4"), (clip_c, "river_birds.mp4")):
        shutil.copy(source, raw / name)
        paths.append(str(raw / name))
    return paths


def _photo_shoot(root: Path) -> List[str]:
    images = root / "04_Images"
    images.mkdir(parents=True, exist_ok=True)
    import numpy as np

    return [
        _write(images / "a_landscape.jpg", _scene(21)),
        _write(images / "b_warm.jpg", _scene(22) * np.array([1.0, 0.95, 0.72], np.float32)),
        _write(images / "c_portrait.jpg", _portrait(23)),
        _write(images / "d_dark.jpg", _scene(24) * 0.35),
    ]


def _create(client, h, tmp_path, kind: str, mode: str, name: str) -> Dict[str, Any]:
    """Create the project, add its files and their licences through the API; returns what the test needs."""
    root = tmp_path / name.lower().replace(" ", "-")
    originals = _documentary_footage(root) if kind == "video" else _photo_shoot(root)
    if mode == "CUSTOM":
        for agent, agent_mode in CUSTOM_AGENTS[kind].items():
            assert client.patch(f"/agents/catalog/{agent}", json={"mode": agent_mode}, headers=h).status_code == 200
    body: Dict[str, Any] = {"name": name, "operating_mode": mode, "brief": {"topic": "the forests and rivers near Sendai"}}
    if kind == "video":
        body.update(type="documentary", target_platforms={"youtube": True, "facebook": True, "instagram": True},
                    target_duration=12, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360")
    else:
        body.update(type="photo", brief={"topic": "a nature series"})
    created = client.post("/projects", json=body, headers=h)
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    intake = client.post(f"/projects/{project_id}/media_intake", json={"project_root": str(root)}, headers=h)
    assert intake.status_code == 200 and intake.json()["assets_created"] == len(originals), intake.text
    evidence = root / "12_License_Evidence" / "own_material.txt"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("Licence evidence: filmed and photographed by the owner")
    for asset in client.get(f"/projects/{project_id}/assets", headers=h).json():
        changed = client.patch(f"/projects/{project_id}/assets/{asset['id']}", headers=h,
                               json={"license_type": "owner-owned", "evidence_pointer": str(evidence), "commercial_use": True})
        assert changed.status_code == 200
    return {"id": project_id, "kind": kind, "mode": mode, "root": root,
            "originals": {p: _sha(p) for p in originals}}


# ─── The owner, working through the dashboard's API ────────────────────────


def _step(client, h, db, project: Dict[str, Any], log: Dict[str, List[str]], worker: str) -> bool:
    """One move: the worker runs a task, or the owner starts a held step or decides at a gate. False when done."""
    if run_worker_once(db, worker_id=worker):
        return True
    db.expire_all()
    detail = client.get(f"/projects/{project['id']}", headers=h).json()
    if detail["status"] == "COMPLETED":
        return False
    pending = client.get("/approvals/pending", params={"project_id": project["id"]}, headers=h).json()
    if pending:
        item = pending[0]
        body = {k: item[k] for k in ("project_id", "approval_type", "artifact_ref", "artifact_version")}
        decided = client.post("/approvals", json={**body, "decision": "APPROVE"}, headers=h)
        assert decided.status_code == 201, decided.text
        log["decided"].append(item["stage_name"])
        return True
    startable = [t for t in detail["tasks"] if t["can_start"]]
    if startable:
        started = client.post(f"/tasks/{startable[0]['id']}/start", headers=h)
        assert started.status_code == 200, started.text
        log["started"].append(startable[0]["stage_name"])
        return True
    stuck = [(t["stage_name"], t["status"], t["hold_reason"], t["error"]) for t in detail["tasks"]
             if t["status"] not in ("SUCCEEDED", "APPROVED")]
    raise AssertionError(f"{project['kind']} project in {project['mode']} is stuck: {stuck}")


def _drive(client, h, db, projects: List[Dict[str, Any]], budget: int = 600) -> Dict[str, Dict[str, List[str]]]:
    """Drive the projects to the end, one move each in turn, as two people sharing one studio would."""
    logs = {p["id"]: {"decided": [], "started": []} for p in projects}
    active = list(projects)
    for n in range(budget):
        if not active:
            return logs
        project = active[n % len(active)]
        if not _step(client, h, db, project, logs[project["id"]], worker=f"worker-{n % 2}"):
            active.remove(project)
    raise AssertionError("the projects did not finish within the move budget")


# ─── What "finished with nothing skipped" means ────────────────────────────


def _latest(db, project_id: str) -> Dict[int, Task]:
    db.expire_all()
    latest: Dict[int, Task] = {}
    for task in db.query(Task).filter(Task.project_id == project_id).order_by(Task.created_at, Task.id):
        latest[task.stage] = task
    return latest


def _check_finished(db, project: Dict[str, Any], log: Dict[str, List[str]]) -> None:
    db.expire_all()
    row = db.get(Project, project["id"])
    assert row.status.value == "COMPLETED"
    stages = pipeline_stages(row.type)
    latest = _latest(db, project["id"])
    # Every step of the project's own pipeline ran, and no step of the other pipeline did.
    assert set(latest) == {int(s) for s in stages}
    for stage, task in latest.items():
        assert task.status in (TaskStatus.SUCCEEDED, TaskStatus.APPROVED), (WorkflowStage(stage).name, task.status)
        if STAGE_AGENTS[WorkflowStage(stage)]:  # an agent's step: it has a result that says it worked
            output = db.get(AgentOutput, task.output_id) if task.output_id else None
            assert output is not None and output.error is None and output.validation_status.value == "VALID", \
                WorkflowStage(stage).name
    # Every gate has a decision; the owner-only ones were the owner's, in every mode.
    approvals = db.query(Approval).filter(Approval.project_id == project["id"]).all()
    gates = [g for g in APPROVAL_GATES if g in stages]
    approved_types = {a.approval_type: a for a in approvals if a.decision.value == "APPROVE"}
    for gate in gates:
        approval = approved_types.get(machine.APPROVAL_TYPE_BY_GATE[gate])
        assert approval is not None, f"no approval at {gate.name}"
        if gate in OWNER_ONLY_GATES:
            assert approval.decided_by is not None and approval.comments != AUTOMATIC, gate.name
    creative = {g.name for g in gates if g in CREATIVE_GATES}
    decided_by_owner = set(log["decided"]) & creative
    auto = {g.name for g in gates if g in CREATIVE_GATES
            and approved_types[machine.APPROVAL_TYPE_BY_GATE[g]].comments == AUTOMATIC}
    if project["mode"] in ("AUTO", "CUSTOM"):
        # A creative gate in AUTO approves itself, unless its result has something for the owner to look at.
        for gate in creative - auto:
            approval = approved_types[machine.APPROVAL_TYPE_BY_GATE[WorkflowStage[gate]]]
            if project["mode"] == "CUSTOM" and gate not in CUSTOM_AUTO_GATES[project["kind"]]:
                continue
            looked_at = db.get(AgentOutput, int(approval.artifact_ref.split(":")[1])).output_json
            assert needs_owner_look(looked_at), f"{gate} waited for the owner with nothing to look at"
            assert gate in decided_by_owner
    if project["mode"] == "AUTO":
        assert auto, "no creative gate approved itself in AUTO"
    elif project["mode"] in ("HYBRID", "MANUAL"):
        assert not auto and decided_by_owner == creative
    # MANUAL: every agent step waited for the owner to start it.
    agent_steps = {WorkflowStage(s).name for s in latest if STAGE_AGENTS[WorkflowStage(s)]}
    if project["mode"] == "MANUAL":
        assert set(log["started"]) == agent_steps
    elif project["mode"] in ("AUTO", "HYBRID"):
        assert log["started"] == []
    # The originals were never changed, and nothing was written next to them.
    for path, sha in project["originals"].items():
        assert _sha(path) == sha, path
    # The delivery is there.
    final = latest[int(stages[-1])]
    result = db.get(AgentOutput, final.output_id).output_json
    if project["kind"] == "video":
        report = result["final_report"]
        assert os.path.getsize(report["delivery_report_path"]) > 0
        with zipfile.ZipFile(report["delivery_zip_path"]) as archive:
            assert "delivery_manifest.json" in archive.namelist()
    else:
        zips = [v for v in _values(result) if isinstance(v, str) and v.endswith(".zip")]
        assert zips and all(os.path.isfile(z) for z in zips), sorted(result)
        with zipfile.ZipFile(zips[0]) as archive:
            assert "delivery_manifest.json" in archive.namelist()


def _values(tree: Any):
    if isinstance(tree, dict):
        for value in tree.values():
            yield from _values(value)
    elif isinstance(tree, list):
        for value in tree:
            yield from _values(value)
    else:
        yield tree


# ─── The tests ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", MODES)
def test_the_documentary_finishes_in_every_mode(client, db, owner_token, tmp_path, mode):
    h = {"Authorization": f"Bearer {owner_token[0]}"}
    project = _create(client, h, tmp_path, "video", mode, f"Sendai Nature {mode}")
    logs = _drive(client, h, db, [project])
    _check_finished(db, project, logs[project["id"]])
    if mode == "CUSTOM":  # agent-04 (editing plan) waited for the owner; the rest ran by themselves
        assert logs[project["id"]]["started"] == ["EDITING_PLAN"]
        assert "EDITING_PLAN_APPROVAL" in logs[project["id"]]["decided"]
        # agent-05 (colour) is AUTO, but the red test-pattern clip needs a look, so the owner decided (checked above)


def test_a_one_colour_picture_gets_a_readable_colour_message():
    import numpy as np

    from app.grading import grade

    red = np.zeros((90, 160, 3), np.float32)
    red[..., 0] = 0.8  # like the red test-pattern clip: no green at all
    before = grade.measure([red])
    result = grade.check(before, [red], {"slope": [1, 1, 1], "offset": [0, 0, 0], "power": [1, 1, 1],
                                         "saturation": 1.0}, 0.45)
    cast = next(p for p in result["problems"] if p.startswith("colour cast"))
    assert "one colour fills the picture" in cast and "%" not in cast


@pytest.mark.parametrize("mode", MODES)
def test_the_photo_project_finishes_in_every_mode(client, db, owner_token, tmp_path, mode):
    h = {"Authorization": f"Bearer {owner_token[0]}"}
    project = _create(client, h, tmp_path, "photo", mode, f"Nature Photos {mode}")
    logs = _drive(client, h, db, [project])
    _check_finished(db, project, logs[project["id"]])
    if mode == "CUSTOM":  # agent-15 (colour) waited for the owner; agent-17 (design) passed the edit gate itself
        assert logs[project["id"]]["started"] == ["PHOTO_COLOR"]
        assert "PHOTO_EDIT_APPROVAL" not in logs[project["id"]]["decided"]


def test_both_projects_at_once(client, db, owner_token, tmp_path):
    h = {"Authorization": f"Bearer {owner_token[0]}"}
    video = _create(client, h, tmp_path, "video", "HYBRID", "Sendai Together")
    photo = _create(client, h, tmp_path, "photo", "HYBRID", "Photos Together")
    logs = _drive(client, h, db, [video, photo])
    for project in (video, photo):
        _check_finished(db, project, logs[project["id"]])
    # Each project's results stay in its own folder.
    for project, other in ((video, photo), (photo, video)):
        for output in db.query(AgentOutput).filter(AgentOutput.project_id == project["id"]):
            assert str(other["root"]) not in str(output.output_json), output.agent_id
    # The owner's decisions were recorded once each, against the right project.
    for project in (video, photo):
        mine = db.query(Approval).filter(Approval.project_id == project["id"], Approval.decided_by.isnot(None)).count()
        assert mine == len(logs[project["id"]]["decided"])
