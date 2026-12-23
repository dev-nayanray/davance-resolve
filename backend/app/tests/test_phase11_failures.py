"""Phase 11: the studio under failure — power, network, disk and Resolve — and the cost totals.

Each failure happens in the middle of a real run (generated footage and photos, driven through the API as the owner
would). Each must end with a clear reason, nothing delivered by mistake, and the project finishing once the problem is
gone. Every approval is a test approval in a throwaway test database.
"""
from __future__ import annotations

import errno
import os
import socket
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import pytest

from app.db.models import AgentOutput, AIUsageEntry, Event, Render, RenderStatus, Task
from app.photo import engine as photo_engine_module
from app.tests.test_phase11_integration import _check_finished, _create, _drive, _step
from app.workflow import machine
from app.workflow.reaper import reap_once
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus

pytestmark = pytest.mark.integration
STOPPED = ("FAILED", "NEEDS_REVIEW", "BLOCKED")


def _auth(owner_token) -> Dict[str, str]:
    return {"Authorization": f"Bearer {owner_token[0]}"}


def _until(client, h, db, project, stage: WorkflowStage, log=None) -> Task:
    """Drive the project until `stage` is queued (not yet run); returns that task."""
    log = log if log is not None else {"decided": [], "started": []}
    for _ in range(300):
        db.expire_all()
        queued = (db.query(Task).filter(Task.project_id == project["id"], Task.stage == int(stage),
                                        Task.status == TaskStatus.QUEUED).first())
        if queued is not None:
            return queued
        assert _step(client, h, db, project, log, worker="w"), f"the project ended before {stage.name}"
    raise AssertionError(f"{stage.name} was never queued")


def _run_until_stuck(client, h, db, project) -> List[Dict[str, Any]]:
    """Drive until nothing more can happen without the owner fixing something; returns the stopped steps."""
    log = {"decided": [], "started": []}
    for _ in range(300):
        try:
            if not _step(client, h, db, project, log, worker="w"):
                return []
        except AssertionError as exc:
            if "is stuck" not in str(exc):
                raise
            detail = client.get(f"/projects/{project['id']}", headers=h).json()
            return [t for t in detail["tasks"] if t["status"] not in ("SUCCEEDED", "APPROVED")]
    raise AssertionError("never settled")


# ─── Power: a worker dies in the middle of a step ──────────────────────────


@pytest.mark.parametrize("kind,stage", [("video", WorkflowStage.RENDER), ("photo", WorkflowStage.PHOTO_EXPORT)])
def test_power_cut_in_the_middle_of_a_step(client, db, owner_token, tmp_path, kind, stage):
    h = _auth(owner_token)
    project = _create(client, h, tmp_path, kind, "HYBRID", f"Power {kind}")
    log = {"decided": [], "started": []}
    task = _until(client, h, db, project, stage, log)
    # The worker takes the step and the power goes: no more heartbeats, and for the photos a half-written file.
    claimed = machine.start_task(db, task.id, worker_id="worker-without-power")
    half_render = None
    if kind == "video":  # the power went while the render was being checked (seen on the live run)
        out_dir = os.path.join(str(project["root"]), "09_Exports", "cut-off")
        os.makedirs(out_dir, exist_ok=True)
        half_path = os.path.join(out_dir, "documentary_v01_youtube_16x9.mp4")
        with open(half_path, "wb") as half:
            half.write(b"\x00\x00\x00\x18ftypmp42 half a video")
        half_render = Render(project_id=project["id"], task_id=task.id, preset="youtube_16x9", file_path=half_path,
                             filename=os.path.basename(half_path), version=1, status=RenderStatus.VERIFYING,
                             idempotency_key=f"render:{project['id']}:{task.id}:youtube_16x9:{claimed.input_version}")
        db.add(half_render)
    if kind == "photo":
        out_dir = os.path.join(str(project["root"]), "09_Exports", "photos", claimed.input_version or "initial")
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "a_landscape.jpg"), "wb") as half:
            half.write(b"\xff\xd8\xff\xe0 half a jpeg")
    claimed.heartbeat_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    db.commit()
    assert reap_once(db) >= 1  # the reaper notices and gives the step back
    db.expire_all()
    assert db.get(Task, task.id).status == TaskStatus.QUEUED
    more = _drive(client, h, db, [project])[project["id"]]
    _check_finished(db, project, {"decided": log["decided"] + more["decided"], "started": []})
    assert db.query(AgentOutput).filter(AgentOutput.task_id == task.id).count() == 1  # one result, no duplicate
    if kind == "video":
        cut_off = db.get(Render, half_render.id)
        assert cut_off.status == RenderStatus.FAILED and cut_off.error.startswith("interrupted:")
        with open(cut_off.file_path, "rb") as kept:  # left as it was, never overwritten
            assert kept.read().endswith(b"half a video")
        renders = db.query(Render).filter(Render.project_id == project["id"], Render.id != cut_off.id).all()
        assert renders and all(r.status == RenderStatus.COMPLETED for r in renders)
        assert all(r.file_path != cut_off.file_path for r in renders)
        assert db.query(Event).filter(Event.task_id == task.id, Event.event_type == "render_interrupted").count() == 1
    else:  # the half-written file was replaced by a whole one, which QC checked
        qc = db.get(AgentOutput, _latest_output_task(db, project["id"], WorkflowStage.PHOTO_QC).output_id).output_json
        assert qc["counts"]["fail"] == 0 and qc["counts"]["pass"] >= 1


def _latest_output_task(db, project_id, stage):
    db.expire_all()
    return (db.query(Task).filter(Task.project_id == project_id, Task.stage == int(stage))
            .order_by(Task.created_at.desc()).first())


# ─── Network: nothing outside this computer can be reached ─────────────────


def test_no_network_both_projects_still_finish(client, db, owner_token, tmp_path, monkeypatch):
    attempts: List[Any] = []
    real_connect = socket.socket.connect

    def refuse(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "::1", "localhost"):
            attempts.append(host)
            raise OSError(errno.ENETUNREACH, "Network is unreachable (Phase 11 test)")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: (_ for _ in ()).throw(OSError("no DNS (Phase 11 test)")))
    h = _auth(owner_token)
    video = _create(client, h, tmp_path, "video", "HYBRID", "Offline Documentary")
    photo = _create(client, h, tmp_path, "photo", "HYBRID", "Offline Photos")
    logs = _drive(client, h, db, [video, photo])
    for project in (video, photo):
        _check_finished(db, project, logs[project["id"]])
    assert attempts == []  # nothing in the pipeline even tried to reach the internet


# ─── Disk: no space left in the middle of an export ────────────────────────


def test_disk_full_in_the_middle_of_the_photo_export(client, db, owner_token, tmp_path, monkeypatch):
    h = _auth(owner_token)
    project = _create(client, h, tmp_path, "photo", "HYBRID", "Disk Full Photos")
    real_save = photo_engine_module.save_image
    written: List[str] = []

    def save_until_full(rgb, path, **kwargs):
        if "09_Exports" in path and written:  # the second exported file: half reaches the disk, then it is full
            with open(path, "wb") as half:
                half.write(b"\xff\xd8\xff\xe0 half")
            raise OSError(errno.ENOSPC, "No space left on device", path)
        if "09_Exports" in path:
            written.append(path)
        return real_save(rgb, path, **kwargs)

    monkeypatch.setattr(photo_engine_module, "save_image", save_until_full)
    stopped = _run_until_stuck(client, h, db, project)
    assert [t["stage_name"] for t in stopped if t["status"] in STOPPED] == ["PHOTO_EXPORT"], stopped
    export = next(t for t in stopped if t["stage_name"] == "PHOTO_EXPORT")
    assert export["status"] == "NEEDS_REVIEW" and export["can_retry"], export  # waits for the owner
    assert export["error"].startswith("disk_full: the disk is full") and "Try again" in export["error"]
    # Not retried by itself: trying again cannot help until there is room.
    from scripts.worker_loop import run_worker_once

    assert run_worker_once(db, worker_id="w") is False
    db.expire_all()
    assert db.get(Task, export["id"]).status == TaskStatus.NEEDS_REVIEW
    for gate in ("final",):  # nothing can be approved or delivered from the failed attempt
        assert client.post(f"/projects/{project['id']}/photos/decision", json={"gate": gate, "decision": "APPROVE"},
                           headers=h).status_code in (409, 422)
    assert client.get(f"/projects/{project['id']}/photos/download", headers=h).status_code == 409
    # Space is freed; the owner presses Try again; the project finishes with whole files.
    monkeypatch.setattr(photo_engine_module, "save_image", real_save)
    assert client.post(f"/tasks/{export['id']}/retry", headers=h).status_code == 200
    logs = _drive(client, h, db, [project])
    plan_and_edit = ["PHOTO_PLAN_APPROVAL", "PHOTO_EDIT_APPROVAL"]
    _check_finished(db, project, {"decided": plan_and_edit + logs[project["id"]]["decided"], "started": []})
    qc = db.get(AgentOutput, _latest_output_task(db, project["id"], WorkflowStage.PHOTO_QC).output_id).output_json
    assert qc["counts"]["fail"] == 0


# ─── Resolve: Resolve closes in the middle of a photo export ────────────────


def test_resolve_closes_in_the_middle_of_the_photo_export(client, db, owner_token, tmp_path, monkeypatch):
    from app.photo import runner
    from app.tests.test_photo_resolve import _adapter, _engine

    resolve, adapter = _adapter(tmp_path, monkeypatch)
    sent: List[str] = []
    state = {"close_once": True}
    engine = _engine(adapter, sent)
    real_run = engine.run

    def run_and_close(command, **kwargs):
        if command == "photo_export_status" and state["close_once"]:
            state["close_once"] = False
            resolve.close()  # Resolve quits while the export runs
        return real_run(command, **kwargs)

    engine.run = run_and_close
    monkeypatch.setattr(runner, "photo_engine", lambda *a, **k: engine)
    h = _auth(owner_token)
    project = _create(client, h, tmp_path, "photo", "HYBRID", "Spring Shoot")  # the stand-in's project name
    stopped = _run_until_stuck(client, h, db, project)
    export = next(t for t in stopped if t["stage_name"] == "PHOTO_EXPORT")
    assert export["status"] in STOPPED and export["can_retry"], export
    assert "resolve" in export["error"].lower(), export["error"]
    assert client.get(f"/projects/{project['id']}/photos/download", headers=h).status_code == 409
    # Resolve is started again; the owner presses Try again.
    first_attempt = sorted(os.listdir(os.path.join(str(project["root"]), "09_Exports", "photos", "initial")))
    assert first_attempt  # Resolve left a cut-off export behind
    resolve.reopen()
    assert adapter.connect()
    engine._opened = False
    assert client.post(f"/tasks/{export['id']}/retry", headers=h).status_code == 200
    logs = _drive(client, h, db, [project])
    _check_finished(db, project, {"decided": ["PHOTO_PLAN_APPROVAL", "PHOTO_EDIT_APPROVAL"]
                                  + logs[project["id"]]["decided"], "started": []})
    assert sent.count("photo_export") == 2
    # The new attempt went to a fresh folder next to the cut-off one; nothing of the first attempt was touched.
    export_out = db.get(AgentOutput, _latest_output_task(db, project["id"], WorkflowStage.PHOTO_EXPORT).output_id)
    assert export_out.output_json["export_dir"].endswith("initial_try2")
    first = os.path.join(str(project["root"]), "09_Exports", "photos", "initial")
    assert sorted(os.listdir(first)) == first_attempt


# ─── Costs: the ledger, the Cost page and the provider's invoice agree ─────


def test_cost_totals_match_the_providers_invoice(client, db, owner_token, tmp_path, monkeypatch):
    from app.ai import budget
    from app.ai import client as ai_client

    price = (2.5, 10.0)  # dollars per million tokens, as a provider's price list
    invoice: List[float] = []

    class PricedProvider(ai_client.MockLLMProvider):
        """The mock's answers, billed as a provider bills: tokens times price, one invoice line per call."""

        name = "priced-test"

        def structured(self, *args, **kwargs):
            result = super().structured(*args, **kwargs)
            result.provider, result.model = self.name, "priced-1"
            result.cost_usd = budget.cost_of(result.prompt_tokens, result.completion_tokens, price)
            invoice.append(result.cost_usd)
            return result

    monkeypatch.setattr(ai_client, "_client", ai_client.BudgetedProvider(PricedProvider(), "priced-1", price, 50.0))
    h = _auth(owner_token)
    video = _create(client, h, tmp_path, "video", "HYBRID", "Costed Documentary")
    photo = _create(client, h, tmp_path, "photo", "HYBRID", "Costed Photos")
    logs = _drive(client, h, db, [video, photo])
    for project in (video, photo):
        _check_finished(db, project, logs[project["id"]])
    assert invoice, "no AI call was made, so there is nothing to compare"
    billed = round(sum(invoice), 6)
    ledger = db.query(AIUsageEntry).all()
    assert len(ledger) == len(invoice) and all(e.status == "OK" for e in ledger)
    assert round(sum(e.cost_usd for e in ledger), 6) == billed
    costs = client.get("/dashboard/costs", headers=h).json()
    assert round(costs["total_usd"], 6) == billed
    assert costs["ai_calls"] == len(invoice)
    by_project = {line["key"]: line["cost_usd"] for line in costs["by_project"]}
    outputs = db.query(AgentOutput).all()
    for project in (video, photo):
        mine = sum(o.cost_usd for o in outputs if o.project_id == project["id"])
        assert round(by_project.get(project["id"], 0.0), 6) == round(mine, 6)
    stats = client.get("/dashboard/stats", headers=h).json()
    assert round(stats["total_cost_usd"], 6) == billed  # the task totals say the same
    assert round(costs["ai_month"]["spent_usd"], 6) == billed


# ─── Memory: the local render can be held to a few threads ─────────────────


def test_ffmpeg_threads_setting_limits_the_render_and_ffmpeg_accepts_it(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.render import mock_renderer

    args = ["-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=1", "-filter_complex", "[0:v]hflip[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", str(tmp_path / "out.mp4")]
    get_settings.cache_clear()
    monkeypatch.delenv("FFMPEG_THREADS", raising=False)
    assert mock_renderer._thread_limits(args) == args  # not set: exactly as before
    monkeypatch.setenv("FFMPEG_THREADS", "2")
    get_settings.cache_clear()
    try:
        limited = mock_renderer._thread_limits(args)
        assert limited[:2] == ["-filter_complex_threads", "2"]
        assert limited[-3:] == ["-threads", "2", str(tmp_path / "out.mp4")]
        mock_renderer._run_ffmpeg(args)  # ffmpeg itself accepts the limits
        assert (tmp_path / "out.mp4").stat().st_size > 0
    finally:
        monkeypatch.delenv("FFMPEG_THREADS", raising=False)
        get_settings.cache_clear()
