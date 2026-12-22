"""Phase 2: the API behind the dashboard. Pause, stop, assign, tasks, costs, previews, sign-in, limits."""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.db.models import AgentOutput, ControllerCommand, ControllerCommandStatus, Task
from app.resolve.client import claim_next_command
from app.media import preview
from app.tests.test_core_defects import _clip, _decide, _drain, _latest, _project_with_clips
from app.tests.test_owner_control import GATES, _approve_until, _auth
from app.workflow import machine
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus
from scripts.worker_loop import run_worker_once


@pytest.fixture
def project(db, tmp_path):
    clips = [_clip(tmp_path / "p" / "02_Raw_Footage" / f"clip{i}.mp4", seconds=4, source=s) for i, s in enumerate(("testsrc", "smptebars"))]
    return _project_with_clips(db, tmp_path / "p", clips)


# ─── pause and stop ───────────────────────────────────────────────────────


def test_pause_holds_new_work_and_resume_continues(client, db, project, owner_token):
    response = client.post(f"/projects/{project.id}/pause", json={"reason": "checking footage"}, headers=_auth(owner_token))
    assert response.status_code == 200 and response.json()["paused_at"]
    assert run_worker_once(db, worker_id="w") is False
    held = _latest(db, project.id, WorkflowStage.PROJECT_INTAKE)
    assert held.status == TaskStatus.PENDING and held.hold_reason == machine.HOLD_PAUSED
    assert client.post(f"/projects/{project.id}/resume", headers=_auth(owner_token)).json()["paused_at"] is None
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.EDITING_PLAN_APPROVAL).status == TaskStatus.WAITING_APPROVAL


def test_a_step_that_is_already_running_finishes_after_pause(db, project):
    task = machine.claim_next_task(db, worker_id="w")
    machine.pause_project(db, project.id, by="1")
    machine.complete_task(db, task.id, output_json={"summary": "done"}, agent_id=task.agent_id, config_version="0",
                          input_version=task.input_version, claim_token=task.claim_token)
    db.expire_all()
    assert db.get(Task, task.id).status == TaskStatus.SUCCEEDED
    assert run_worker_once(db, worker_id="w") is False  # but nothing new starts


def test_stopping_a_running_step_refuses_its_late_result(client, db, project, owner_token):
    task = machine.claim_next_task(db, worker_id="w")
    token = task.claim_token
    response = client.post(f"/tasks/{task.id}/stop", json={"reason": "wrong brief"}, headers=_auth(owner_token))
    assert response.status_code == 200 and response.json()["status"] == "CANCELLED"
    with pytest.raises(Exception):
        machine.complete_task(db, task.id, output_json={"summary": "late"}, agent_id=task.agent_id, config_version="0",
                              input_version=task.input_version, claim_token=token)
    db.rollback()
    db.expire_all()
    stopped = db.get(Task, task.id)
    assert stopped.status == TaskStatus.CANCELLED and stopped.output_id is None and "wrong brief" in stopped.error
    assert run_worker_once(db, worker_id="w") is False  # nothing downstream started
    assert client.post(f"/tasks/{task.id}/retry", headers=_auth(owner_token)).json()["status"] == "QUEUED"
    _drain(db)
    assert _latest(db, project.id, WorkflowStage.EDITING_PLAN_APPROVAL).status == TaskStatus.WAITING_APPROVAL


def test_a_finished_step_cannot_be_stopped(client, db, project, owner_token):
    _drain(db)
    done = _latest(db, project.id, WorkflowStage.MEDIA_SCAN)
    assert client.post(f"/tasks/{done.id}/stop", json={"reason": "x"}, headers=_auth(owner_token)).status_code == 409


# ─── assignment ───────────────────────────────────────────────────────────


def test_an_assigned_editor_may_retry_that_step_and_no_other(client, db, project, owner_token, editor_token, viewer_token):
    task = machine.claim_next_task(db, worker_id="w")
    machine.stop_task(db, task.id, by="1", reason="test")
    other = _latest(db, project.id, WorkflowStage.MEDIA_SCAN)
    editor, owner = _auth(editor_token), _auth(owner_token)
    assert client.post(f"/tasks/{task.id}/retry", headers=editor).status_code == 403
    assert client.patch(f"/tasks/{task.id}/assign", json={"user_id": viewer_token[1]}, headers=owner).status_code == 409
    assert client.patch(f"/tasks/{task.id}/assign", json={"user_id": editor_token[1]}, headers=editor).status_code == 403
    assert client.patch(f"/tasks/{task.id}/assign", json={"user_id": editor_token[1]}, headers=owner).json()["assigned_to"] == editor_token[1]
    mine = client.get("/tasks", params={"assigned_to_me": True}, headers=editor).json()
    assert [t["id"] for t in mine] == [task.id]
    assert client.post(f"/tasks/{task.id}/retry", headers=editor).status_code == 200
    if other is not None:
        assert client.post(f"/tasks/{other.id}/start", headers=editor).status_code == 403


def test_owner_actions_stay_owner_only(client, db, project, editor_token, viewer_token):
    task_id = db.query(Task.id).first()[0]
    for token in (editor_token, viewer_token):
        for method, path, body in (
            ("POST", f"/projects/{project.id}/pause", {}), ("POST", f"/projects/{project.id}/resume", None),
            ("POST", f"/tasks/{task_id}/stop", {"reason": "x"}), ("PATCH", f"/tasks/{task_id}/assign", {"user_id": None}),
            ("GET", "/users", None),
        ):
            assert client.request(method, path, json=body, headers=_auth(token)).status_code == 403, (path, token)


# ─── task list and detail ─────────────────────────────────────────────────


def test_task_detail_shows_result_history_and_every_version(client, db, project, owner_token):
    _drain(db)
    _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN, machine.ApprovalDecision.REQUEST_CHANGES)
    _drain(db)
    plan = _latest(db, project.id, WorkflowStage.EDITING_PLAN)
    detail = client.get(f"/tasks/{plan.id}", headers=_auth(owner_token)).json()
    assert detail["output"]["shots"] and detail["responsible"] == "Video Editing & Storytelling"
    assert [v["status"] for v in detail["versions"]] == ["SUPERSEDED", "SUCCEEDED"]
    assert {"QUEUED", "RUNNING", "SUCCEEDED"} <= {e["to_state"] for e in detail["events"]}


def test_task_pages_show_the_same_status_as_the_project_page(client, db, project, owner_token):
    _drain(db)
    owner = _auth(owner_token)
    plan = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.EDITING_PLAN).output_id)
    response = client.post("/approvals", headers=owner, json={
        "project_id": project.id, "approval_type": "editing_plan", "artifact_ref": f"agent_outputs:{plan.id}",
        "artifact_version": plan.artifact_version, "decision": "APPROVE"})
    assert response.status_code in (200, 201), response.text
    running = machine.claim_next_task(db, worker_id="w")  # the step the approval released
    machine.stop_task(db, running.id, by="1", reason="test")
    on_project = {t["id"]: t["work_status"] for t in client.get(f"/projects/{project.id}", headers=owner).json()["tasks"]}
    in_list = {t["id"]: t["work_status"] for t in client.get("/tasks", params={"limit": 500}, headers=owner).json()}
    assert {i: in_list[i] for i in on_project} == on_project
    assert on_project[running.id] == "CANCELLED"
    assert "OWNER APPROVED" in on_project.values()
    for task_id, label in on_project.items():
        assert client.get(f"/tasks/{task_id}", headers=owner).json()["work_status"] == label


def test_task_list_filters_by_agent(client, db, project, viewer_token):
    _drain(db)
    rows = client.get("/tasks", params={"component": "agent-04"}, headers=_auth(viewer_token)).json()
    assert rows and {r["stage_name"] for r in rows} == {"EDITING_PLAN"}
    assert client.get("/tasks", params={"component": "agent-99"}, headers=_auth(viewer_token)).status_code == 404


# ─── costs ────────────────────────────────────────────────────────────────


def test_costs_add_up_to_what_was_recorded(client, db, project, viewer_token):
    _drain(db)
    db.add(AgentOutput(project_id=project.id, agent_id="A03", config_version="t", cost_usd=0.25,
                       output_json={"ai_usage": {"provider": "anthropic", "model": "m", "calls": 2, "prompt_tokens": 10, "completion_tokens": 5}}))
    db.commit()
    costs = client.get("/dashboard/costs", headers=_auth(viewer_token)).json()
    recorded = sum(o.cost_usd for o in db.query(AgentOutput))
    assert costs["total_usd"] == pytest.approx(recorded) and costs["total_usd"] >= 0.25
    assert {"mock", "anthropic"} <= set(costs["providers"])
    model = next(m for m in costs["by_model"] if m["key"] == "anthropic / m")
    assert (model["calls"], model["prompt_tokens"], model["completion_tokens"]) == (2, 10, 5)
    assert costs["by_project"][0]["label"] == project.name


def test_resolve_status_reports_only_what_the_queue_shows(client, db, viewer_token):
    empty = client.get("/dashboard/resolve", headers=_auth(viewer_token)).json()
    assert empty["last_claimed_at"] is None and empty["resolve_api_verified"] is False
    assert set(empty["commands"]) == {s.value for s in ControllerCommandStatus}
    db.add_all([
        ControllerCommand(id="c1", command="ping", payload={}),
        ControllerCommand(id="c2", command="ping", payload={}, status=ControllerCommandStatus.FAILED, error="Resolve is not open"),
    ])
    db.commit()
    assert claim_next_command(db, controller_id="mac")["command_id"] == "c1"
    status = client.get("/dashboard/resolve", headers=_auth(viewer_token)).json()
    assert status["commands"]["CLAIMED"] == 1 and status["commands"]["FAILED"] == 1
    assert status["last_claimed_at"] and status["last_error"] == "Resolve is not open"
    assert status["resolve_api_verified"] is False


# ─── previews ─────────────────────────────────────────────────────────────


def _pending(client, owner_token, approval_type):
    items = client.get("/approvals/pending", headers=_auth(owner_token)).json()
    return next(i for i in items if i["approval_type"] == approval_type)


def _fetch(client, url):
    return client.get(url)  # no login on purpose: the signed link is the permission


def test_each_decision_shows_what_it_is_about(client, db, project, owner_token):
    _drain(db)
    shots = _pending(client, owner_token, "editing_plan")["previews"]
    assert len(shots) == 2 and all(p["kind"] == "image" for p in shots)
    frame = _fetch(client, shots[0]["url"])
    assert frame.status_code == 200 and frame.headers["content-type"] == "image/jpeg" and frame.content[:2] == b"\xff\xd8"
    _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN)
    _drain(db)
    color = _pending(client, owner_token, "color_grade")["previews"]
    assert [p["label"] for p in color] == ["Shot 1 before", "Shot 1 after", "Shot 2 before", "Shot 2 after"]
    frames = [_fetch(client, p["url"]) for p in color]
    assert all(f.status_code == 200 for f in frames)
    assert any(after.content != before.content for before, after in zip(frames[::2], frames[1::2]))  # the grade is visible
    _decide(db, project.id, "color_grade", WorkflowStage.COLOR)
    _drain(db)
    audio = _pending(client, owner_token, "audio_mix")["previews"]
    assert audio and audio[0]["kind"] == "audio" and _fetch(client, audio[0]["url"]).status_code == 200
    # Phase 8: the finished mix of each cut comes first, with its loudness; then the cleaned clips.
    assert audio[0]["label"].endswith(" mix") and "main mix" in [p["label"] for p in audio]
    assert "LUFS" in audio[0]["caption"]
    for approval_type, stage in GATES[2:4]:
        _decide(db, project.id, approval_type, stage)
        _drain(db)
    video = _pending(client, owner_token, "final_render")["previews"]
    # Phase 7: the main edit first, then Agent 4's highlight (and short, when there is footage for one) with it.
    assert {p["kind"] for p in video} == {"video"} and _fetch(client, video[0]["url"]).headers["content-type"] == "video/mp4"
    assert not video[0]["caption"].startswith(("highlight", "short"))
    assert all(p["caption"].startswith(("highlight", "short")) for p in video[1:])
    _decide(db, project.id, "final_render", WorkflowStage.POST_RENDER_QC)
    _drain(db)
    package = _pending(client, owner_token, "package")["previews"]
    assert [p["kind"] for p in package].count("image") == 3 and package[-1]["kind"] == "video"


def test_a_changed_or_expired_preview_link_is_refused(client, db, project, owner_token, tmp_path):
    _drain(db)
    url = _pending(client, owner_token, "editing_plan")["previews"][0]["url"]
    query = parse_qs(urlparse(url).query)
    other = preview.sign(str(tmp_path / "p" / "12_License_Evidence" / "owner.txt"))
    tampered = f"/media/preview?p={parse_qs(urlparse(other).query)['p'][0]}&e={query['e'][0]}&s={query['s'][0]}"
    assert _fetch(client, tampered).status_code == 403
    assert _fetch(client, other).status_code == 403  # validly signed, but not a media file
    expired = preview.sign(str(tmp_path / "p" / "02_Raw_Footage" / "clip0.mp4"), seconds=-1)
    assert _fetch(client, expired).status_code == 403


def test_only_media_inside_the_project_can_be_previewed(db, project, tmp_path):
    outside = _clip(tmp_path / "elsewhere" / "x.mp4", seconds=1)
    inside = str(tmp_path / "p" / "02_Raw_Footage" / "clip0.mp4")
    assert preview.allowed(inside, project) and not preview.allowed(outside, project)
    assert not preview.allowed(str(tmp_path / "p" / "02_Raw_Footage" / ".." / ".." / "elsewhere" / "x.mp4"), project)


# ─── sign-in ──────────────────────────────────────────────────────────────


def test_sign_in_keeps_the_refresh_token_in_an_httponly_cookie(client, owner_token):
    response = client.post("/auth/login", json={"email": "owner@example.com", "password": "test1234"})
    cookie = response.headers["set-cookie"]
    assert "davance_refresh=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    refreshed = client.post("/auth/refresh")  # no body: the cookie alone
    assert refreshed.status_code == 200 and refreshed.json()["access_token"]
    assert client.post("/auth/logout").status_code == 204
    client.cookies.clear()
    assert client.post("/auth/refresh").status_code == 401


def test_wrong_passwords_pause_only_that_account(client, owner_token, editor_token):
    from app.routers import auth

    auth._failures.clear()
    try:
        for _ in range(5):
            assert client.post("/auth/login", json={"email": "owner@example.com", "password": "wrong"}).status_code == 401
        assert client.post("/auth/login", json={"email": "owner@example.com", "password": "test1234"}).status_code == 429
        assert client.post("/auth/login", json={"email": "editor@example.com", "password": "test1234"}).status_code == 200
    finally:
        auth._failures.clear()


def test_request_limits_count_each_person_separately():
    """Every browser reaches the API through the dashboard proxy, so the address alone is not a person."""
    from app.auth.security import RateLimitMiddleware

    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, user_limit=3, address_limit=2)
    app.get("/ping")(lambda: {"ok": True})
    client = TestClient(app)
    first, second = ({"Authorization": f"Bearer {create_access_token(i, f'u{i}@example.com', 'owner')}"} for i in (1, 2))
    assert [client.get("/ping", headers=first).status_code for _ in range(4)] == [200, 200, 200, 429]
    assert client.get("/ping", headers=second).status_code == 200  # same address, another person
    assert [client.get("/ping").status_code for _ in range(3)] == [200, 200, 429]
