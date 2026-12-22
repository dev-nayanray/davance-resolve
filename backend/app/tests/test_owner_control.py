"""Owner control: approvals list, retry, restart, operating modes and agent permissions."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.agents import permissions
from app.agents.catalog import COMPONENTS
from app.db.models import AgentOutput, AgentSetting, Approval, ApprovalDecision, Event, Project, ProjectAsset, Task
from app.tests.test_core_defects import _clip, _decide, _drain, _latest, _project_with_clips
from app.workflow import machine
from app.workflow.modes import OWNER_ONLY_GATES, OperatingMode
from app.workflow.stages import APPROVAL_GATES, WorkflowStage
from app.workflow.states import ProjectStatus, TaskStatus
from scripts.worker_loop import run_worker_once

GATES = (
    ("editing_plan", WorkflowStage.EDITING_PLAN),
    ("color_grade", WorkflowStage.COLOR),
    ("audio_mix", WorkflowStage.AUDIO),
    ("final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW),
    ("final_render", WorkflowStage.POST_RENDER_QC),
    ("package", WorkflowStage.SOCIAL_PUBLISHING_PACKAGE),
    ("publish", WorkflowStage.SOCIAL_PUBLISHING_PACKAGE),
)


@pytest.fixture
def project(db, tmp_path):
    clip = _clip(tmp_path / "p" / "02_Raw_Footage" / "clip.mp4", seconds=5)
    # A 4 s plan for 5 s of footage: nothing missing, so AUTO has nothing to show the owner.
    return _project_with_clips(db, tmp_path / "p", [clip], target_duration=4)


def _auth(token) -> dict:
    return {"Authorization": f"Bearer {token[0]}"}


def _approve_until(db, project_id: str, last: str) -> None:
    _drain(db)
    for approval_type, stage in GATES:
        _decide(db, project_id, approval_type, stage)
        _drain(db)
        if approval_type == last:
            return


# ─── approvals ────────────────────────────────────────────────────────────


def test_pending_approvals_list_exactly_what_is_waiting(client, db, project, owner_token):
    """Walk a whole project using only what the list returns, as the dashboard does."""
    seen = []
    _drain(db)
    for _ in range(len(GATES)):
        pending = client.get("/approvals/pending", headers=_auth(owner_token)).json()
        assert len(pending) == 1
        item = pending[0]
        seen.append(item["approval_type"])
        assert item["summary"] and item["project_name"] == project.name
        body = {k: item[k] for k in ("project_id", "approval_type", "artifact_ref", "artifact_version")}
        response = client.post("/approvals", json={**body, "decision": "APPROVE"}, headers=_auth(owner_token))
        assert response.status_code == 201, response.text
        _drain(db)
    assert seen == [g[0] for g in GATES]
    assert client.get("/approvals/pending", headers=_auth(owner_token)).json() == []
    db.expire_all()
    assert db.get(Project, project.id).status == ProjectStatus.COMPLETED


@pytest.mark.parametrize("role", ["editor_token", "viewer_token"])
def test_only_the_owner_controls_the_work(client, db, project, role, request):
    headers = _auth(request.getfixturevalue(role))
    task_id = db.query(Task.id).first()[0]
    calls = [
        ("GET", "/approvals/pending", None),
        ("POST", "/approvals", {"project_id": project.id, "approval_type": "editing_plan", "artifact_ref": "agent_outputs:1",
                                "artifact_version": "v1", "decision": "APPROVE"}),
        ("POST", f"/tasks/{task_id}/retry", None),
        ("POST", f"/tasks/{task_id}/start", None),
        ("PATCH", f"/tasks/{task_id}/mode", {"mode": "AUTO"}),
        ("PATCH", f"/projects/{project.id}/mode", {"mode": "AUTO"}),
        ("POST", f"/projects/{project.id}/restart", {"stage": 1, "reason": "x"}),
        ("PATCH", "/agents/catalog/agent-07", {"enabled": False}),
    ]
    for method, path, body in calls:
        assert client.request(method, path, json=body, headers=headers).status_code == 403, f"{method} {path}"


def test_a_change_request_needs_a_reason_and_reaches_the_agent(client, db, project, owner_token):
    from app.agents.input_builder import build_agent_input

    _drain(db)
    item = client.get("/approvals/pending", headers=_auth(owner_token)).json()[0]
    body = {k: item[k] for k in ("project_id", "approval_type", "artifact_ref", "artifact_version")}
    body["decision"] = "REQUEST_CHANGES"
    assert client.post("/approvals", json=body, headers=_auth(owner_token)).status_code == 422
    assert client.post("/approvals", json={**body, "comments": "shorter intro"}, headers=_auth(owner_token)).status_code == 201
    redo = _latest(db, project.id, WorkflowStage.EDITING_PLAN)
    assert redo.status == TaskStatus.QUEUED and redo.input_version.endswith(".rev1")
    assert build_agent_input(db, redo)["owner_change_request"]["comments"] == "shorter intro"


@pytest.mark.parametrize("approval_type,stage", GATES)
def test_changes_can_be_requested_at_every_gate_and_the_project_continues(db, project, approval_type, stage):
    index = [g[0] for g in GATES].index(approval_type)
    _drain(db)
    for earlier_type, earlier_stage in GATES[:index]:
        _decide(db, project.id, earlier_type, earlier_stage)
        _drain(db)
    before = _latest(db, project.id, stage).id
    _decide(db, project.id, approval_type, stage, ApprovalDecision.REQUEST_CHANGES)
    _drain(db)
    redo = _latest(db, project.id, stage)
    assert redo.id != before and redo.output_id is not None
    # The rest of the project can still be finished.
    start = index if approval_type != "publish" else index - 1
    for later_type, later_stage in GATES[start:]:
        _decide(db, project.id, later_type, later_stage)
        _drain(db)
    db.expire_all()
    assert db.get(Project, project.id).status == ProjectStatus.COMPLETED


def test_requesting_audio_changes_keeps_the_parallel_graphics_task(db, project):
    _drain(db)
    _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN)
    _drain(db)
    _decide(db, project.id, "color_grade", WorkflowStage.COLOR)
    fusion = _latest(db, project.id, WorkflowStage.FUSION)
    audio = _latest(db, project.id, WorkflowStage.AUDIO)
    fusion_id = fusion.id
    fusion.status = TaskStatus.PENDING  # still waiting for a worker
    fusion.hold_reason = "test"
    db.commit()
    claimed = machine.start_task(db, audio.id)
    machine.complete_task(db, audio.id, output_json={"audio_qc": {"status": "PASS"}}, agent_id="A06", config_version="0",
                          input_version=audio.input_version, claim_token=claimed.claim_token)
    _decide(db, project.id, "audio_mix", WorkflowStage.AUDIO, ApprovalDecision.REQUEST_CHANGES)
    assert db.get(Task, fusion_id).status != TaskStatus.SUPERSEDED


# ─── recovery ─────────────────────────────────────────────────────────────


def test_missing_licence_can_be_fixed_and_the_project_continues(client, db, tmp_path, owner_token):
    clip = _clip(tmp_path / "p" / "02_Raw_Footage" / "clip.mp4", seconds=5)
    project = _project_with_clips(db, tmp_path / "p", [clip], cleared=False)
    _approve_until(db, project.id, "audio_mix")
    stopped = _latest(db, project.id, WorkflowStage.FINAL_RIGHTS_REVIEW)
    assert stopped.status == TaskStatus.BLOCKED and "rights" in stopped.error
    assert db.get(Project, project.id).status == ProjectStatus.NEEDS_REVIEW

    asset_id = db.query(ProjectAsset.id).filter(ProjectAsset.project_id == project.id).scalar()
    evidence = "12_License_Evidence/owner.txt"
    assert client.patch(f"/projects/{project.id}/assets/{asset_id}", headers=_auth(owner_token),
                        json={"license_type": "owner-owned", "evidence_pointer": evidence}).status_code == 200
    response = client.post(f"/tasks/{stopped.id}/retry", headers=_auth(owner_token))
    assert response.status_code == 200 and response.json()["status"] == "QUEUED"
    db.expire_all()
    assert db.get(Project, project.id).status not in {ProjectStatus.NEEDS_REVIEW, ProjectStatus.FAILED}
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.FINAL_RIGHTS_REVIEW).status == TaskStatus.SUCCEEDED


def test_only_stopped_tasks_can_be_retried(client, db, project, owner_token):
    _drain(db)
    done = _latest(db, project.id, WorkflowStage.MEDIA_SCAN)
    assert client.post(f"/tasks/{done.id}/retry", headers=_auth(owner_token)).status_code == 409


def test_restart_makes_a_new_version_and_deletes_nothing(client, db, project, owner_token):
    _approve_until(db, project.id, "publish")
    outputs = db.query(AgentOutput).count()
    response = client.post(f"/projects/{project.id}/restart", headers=_auth(owner_token), json={"stage": 5, "reason": "new idea"})
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.query(AgentOutput).count() == outputs
    assert _latest(db, project.id, WorkflowStage.RENDER).status == TaskStatus.SUPERSEDED
    for approval_type, stage in GATES:
        _drain(db)
        # Old approvals must not carry the new version through any gate.
        item = client.get("/approvals/pending", headers=_auth(owner_token)).json()
        assert [p["approval_type"] for p in item] == [approval_type]
        _decide(db, project.id, approval_type, stage)
    _drain(db)
    db.expire_all()
    assert db.get(Project, project.id).status == ProjectStatus.COMPLETED


def test_repeated_revisions_keep_version_labels_short(db, project):
    _drain(db)
    for _ in range(15):
        _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN, ApprovalDecision.REQUEST_CHANGES)
        _drain(db)
    assert _latest(db, project.id, WorkflowStage.EDITING_PLAN).input_version.endswith(".rev15")
    assert max(len(v) for (v,) in db.query(Task.input_version)) <= 64


def test_a_new_project_waits_for_footage_instead_of_failing(client, db, tmp_path, owner_token):
    created = client.post("/projects", headers=_auth(owner_token), json={"name": "Empty", "type": "youtube_essay"}).json()
    _drain(db)
    tasks = client.get(f"/projects/{created['id']}", headers=_auth(owner_token)).json()["tasks"]
    waiting = [t for t in tasks if t["hold_reason"]]
    assert {t["stage_name"] for t in waiting} == {"MEDIA_SCAN", "RIGHTS_INTAKE"}
    assert all("import media" in t["hold_reason"] and t["status"] == "PENDING" for t in waiting)

    _clip(tmp_path / "p" / "02_Raw_Footage" / "clip.mp4")
    client.post(f"/projects/{created['id']}/media_intake", headers=_auth(owner_token), json={"project_root": str(tmp_path / "p")})
    _drain(db)
    assert _latest(db, created["id"], WorkflowStage.EDITING_PLAN).status == TaskStatus.SUCCEEDED


# ─── modes ────────────────────────────────────────────────────────────────


def test_no_mode_can_approve_rights_render_package_or_publishing(db, project):
    machine.set_project_mode(db, project.id, "AUTO", by="1")
    _drain(db)
    automatic = {a.approval_type.value for a in db.query(Approval).all()}
    assert automatic == {"editing_plan", "color_grade", "audio_mix"}
    assert all(a.decided_by is None for a in db.query(Approval).all())
    rights = _latest(db, project.id, WorkflowStage.FINAL_RIGHTS_REVIEW)
    assert rights.status == TaskStatus.SUCCEEDED
    assert _latest(db, project.id, WorkflowStage.RENDER) is None
    # Every gate is either owner-only or a creative gate that AUTO may pass (Phase 10 adds the photo plan and edit).
    assert OWNER_ONLY_GATES | {
        WorkflowStage.EDITING_PLAN_APPROVAL, WorkflowStage.COLOR_APPROVAL, WorkflowStage.AUDIO_APPROVAL,
        WorkflowStage.PHOTO_PLAN_APPROVAL, WorkflowStage.PHOTO_EDIT_APPROVAL,
    } == set(APPROVAL_GATES)


def test_auto_mode_asks_the_owner_when_there_is_something_to_look_at(db, tmp_path):
    clip = _clip(tmp_path / "p" / "02_Raw_Footage" / "mute.mp4", audio=None, seconds=5)
    project = _project_with_clips(db, tmp_path / "p", [clip], target_duration=4)  # the edit itself has nothing missing
    machine.set_project_mode(db, project.id, "AUTO", by="1")
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.AUDIO_APPROVAL).status == TaskStatus.WAITING_APPROVAL


def test_automatic_approval_is_never_shown_as_the_owners(client, db, project, owner_token):
    machine.set_project_mode(db, project.id, "AUTO", by="1")
    _drain(db)
    tasks = {t["stage_name"]: t for t in client.get(f"/projects/{project.id}", headers=_auth(owner_token)).json()["tasks"]}
    assert tasks["EDITING_PLAN"]["work_status"] == "COMPLETED — NOT VERIFIED"
    assert tasks["EDITING_PLAN_APPROVAL"]["work_status"] == "COMPLETED — NOT VERIFIED"
    _decide_as_owner(client, owner_token)
    tasks = {t["stage_name"]: t for t in client.get(f"/projects/{project.id}", headers=_auth(owner_token)).json()["tasks"]}
    assert tasks["FINAL_RIGHTS_REVIEW"]["work_status"] == "OWNER APPROVED"


def _decide_as_owner(client, owner_token):
    item = client.get("/approvals/pending", headers=_auth(owner_token)).json()[0]
    body = {k: item[k] for k in ("project_id", "approval_type", "artifact_ref", "artifact_version")}
    assert client.post("/approvals", json={**body, "decision": "APPROVE"}, headers=_auth(owner_token)).status_code == 201


def test_manual_mode_runs_nothing_until_the_owner_starts_it(client, db, project, owner_token):
    machine.set_project_mode(db, project.id, "MANUAL", by="1")
    assert run_worker_once(db, worker_id="w") is False
    intake = _latest(db, project.id, WorkflowStage.PROJECT_INTAKE)
    assert intake.status == TaskStatus.PENDING and intake.hold_reason == machine.HOLD_OWNER_START
    assert client.post(f"/tasks/{intake.id}/start", headers=_auth(owner_token)).json()["status"] == "QUEUED"
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.PROJECT_INTAKE).status == TaskStatus.SUCCEEDED
    assert _latest(db, project.id, WorkflowStage.MEDIA_SCAN).hold_reason == machine.HOLD_OWNER_START


def test_custom_mode_follows_each_agent_and_a_task_setting_wins(db, project):
    db.add(AgentSetting(catalog_id="agent-03", mode="MANUAL"))
    db.commit()
    machine.set_project_mode(db, project.id, "CUSTOM", by="1")
    _drain(db)
    analysis = _latest(db, project.id, WorkflowStage.FOOTAGE_ANALYSIS)
    assert _latest(db, project.id, WorkflowStage.MEDIA_SCAN).status == TaskStatus.SUCCEEDED
    assert analysis.hold_reason == machine.HOLD_OWNER_START
    machine.set_task_mode(db, analysis.id, "HYBRID", by="1")
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.FOOTAGE_ANALYSIS).status == TaskStatus.SUCCEEDED


def test_existing_projects_keep_working_as_before(db, project):
    assert project.operating_mode == OperatingMode.HYBRID.value
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.EDITING_PLAN_APPROVAL).status == TaskStatus.WAITING_APPROVAL


# ─── agent permissions ────────────────────────────────────────────────────


def test_switching_an_agent_off_holds_its_work_and_on_releases_it(client, db, project, owner_token):
    off = client.patch("/agents/catalog/agent-04", json={"enabled": False}, headers=_auth(owner_token))
    assert off.status_code == 200 and off.json()["enabled"] is False
    _drain(db)
    task = _latest(db, project.id, WorkflowStage.EDITING_PLAN)
    assert task.status == TaskStatus.PENDING and "switched off" in task.hold_reason
    client.patch("/agents/catalog/agent-04", json={"enabled": True}, headers=_auth(owner_token))
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.EDITING_PLAN).status == TaskStatus.SUCCEEDED


def test_agent_settings_reject_unsafe_values(client, owner_token):
    headers = _auth(owner_token)
    for path, body in (
        ("shared/qc-engine", {"enabled": False}),
        ("agent-04", {"mode": "CUSTOM"}),
        ("agent-04", {"owner_verdict": "VERIFIED"}),
        ("agent-04/shorts", {"enabled": False}),
    ):
        assert client.patch(f"/agents/catalog/{path}", json=body, headers=headers).status_code == 422, path
    entry = client.patch("/agents/catalog/agent-04/shorts", json={"owner_verdict": "NEEDS REVISION"}, headers=headers).json()
    assert next(s for s in entry["sub_agents"] if s["name"] == "Shorts")["status"] == "NEEDS REVISION"


def test_an_agent_cannot_write_outside_its_folders(tmp_path):
    audio = COMPONENTS["agent-07"]
    inside = str(tmp_path / "06_AI_Assets" / "processed_audio" / "a.wav")
    permissions.check_created_files(audio, {"x": [{"processed_path": inside}]}, str(tmp_path))
    for bad in (tmp_path / "02_Raw_Footage" / "a.wav", tmp_path / "06_AI_Assets" / ".." / "03_Audio" / "a.wav", tmp_path.parent / "a.wav"):
        with pytest.raises(permissions.PermissionDenied):
            permissions.check_created_files(audio, {"x": [{"processed_path": str(bad)}]}, str(tmp_path))


def test_a_changed_original_stops_the_project(db, project, monkeypatch):
    from app.agents import a03_real

    clip = db.query(ProjectAsset.file_path).filter(ProjectAsset.project_id == project.id).scalar()
    honest = a03_real.A03Real.produce_output

    def damaging(self, data):
        with open(clip, "ab") as handle:
            handle.write(b"x")
        return honest(self, data)

    monkeypatch.setattr(a03_real.A03Real, "produce_output", damaging)
    _drain(db)
    task = _latest(db, project.id, WorkflowStage.EDITING_PLAN)
    assert task.status == TaskStatus.NEEDS_REVIEW and "original media changed" in task.error


def test_cost_limit_stops_an_agent(db, project):
    from app.db.models import AgentConfig

    db.add(AgentConfig(agent_id="A03", version="t", system_prompt="", schema_version="0", model_id="m", cost_cap_per_project_usd=0.10))
    db.add(AgentOutput(project_id=project.id, agent_id="A03", config_version="t", output_json={}, cost_usd=0.10))
    db.commit()
    _drain(db)
    task = _latest(db, project.id, WorkflowStage.EDITING_PLAN)
    assert task.status == TaskStatus.NEEDS_REVIEW and "cost limit" in task.error


def test_owner_actions_are_in_the_audit_log(client, db, project, owner_token):
    client.patch(f"/projects/{project.id}/mode", json={"mode": "MANUAL"}, headers=_auth(owner_token))
    client.patch("/agents/catalog/agent-07", json={"enabled": False}, headers=_auth(owner_token))
    logged = {(e.event_type, e.by) for e in db.query(Event).all()}
    assert {("project_mode", str(owner_token[1])), ("agent_setting", str(owner_token[1]))} <= logged


def test_render_api_accepts_only_this_projects_cleared_files(client, db, project, owner_token, tmp_path):
    outside = _clip(Path(tmp_path) / "elsewhere.mp4")
    url = f"/projects/{project.id}/renders/dispatch"
    for body in ({"source_clip_path": outside}, {"exports_root": os.path.dirname(outside)}):
        assert client.post(url, json=body, headers=_auth(owner_token)).status_code == 422
