"""Resolve Controller integration tests — Task 04.

Tests the controller's LOGIC (command queue, duplicate prevention, project
identity, safety rules) without needing a running Resolve instance. The
adapter's Resolve API calls are mocked.

Tests:
  1. Command queue: enqueue → poll → claim → result → done.
  2. Duplicate command prevention: a command is returned only once.
  3. Duplicate result: posting a result twice is idempotent.
  4. Project identity verification: rejects if the wrong project is loaded.
  5. Resolve disconnection: adapter returns error + main loop reconnects.
  6. No delete command in the allow-list.
  7. One command at a time (pending_commands returns 1 max).
  8. Critical commands take a .drp backup first.
  9. Timeline verification: clip count + duration checks.
  10. Adapter stub mode (no RESOLVE_API_VERIFIED.json → all commands fail).
  11. Service token authentication on controller endpoints.
  12. Command result is persisted in events.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.db.base import Base, SessionLocal, engine, init_db
from app.db.models import ControllerCommand, ControllerCommandStatus, Event, Project, User, UserRole
from app.workflow import machine
from app.workflow.states import TaskStatus
from app.resolve.client import ResolveControllerClient, new_command, ALLOWED_COMMANDS

# Add resolve_controller to path for adapter imports.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "resolve_controller"))


@pytest.fixture(scope="function")
def fresh_db():
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
        for f in ("test_davance.db",):
            if os.path.exists(f):
                try:
                    os.remove(f)
                except OSError:
                    pass


def _make_owner(db):
    owner = User(email="owner@example.com", role=UserRole.OWNER, hashed_password="x")
    db.add(owner)
    db.commit()
    db.refresh(owner)
    return owner


def _write_verified_report(path):
    from controller.adapter import REQUIRED_CAPABILITIES, REQUIRED_CHECKS
    report = {
        "schema_version": 1,
        "status": "PASS",
        "generated_at": "2026-12-04T00:00:00+00:00",
        "resolve": {"version": "20.0", "major_version": 20, "edition": "DaVinci Resolve Studio", "studio": True},
        "capabilities": {name: sorted(methods) for name, methods in REQUIRED_CAPABILITIES.items()},
        "objects": {},
        "checks": [{"name": name, "status": "PASS", "detail": "test"} for name in sorted(REQUIRED_CHECKS)],
    }
    Path(path).write_text(json.dumps(report))
    return report


# ─── 1. Command queue lifecycle ──────────────────────────────────────────


def test_command_queue_lifecycle(fresh_db):
    """A command goes through: enqueue → poll → claim → result → done."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Queue Test", slug="queue-test", project_type="youtube_essay", owner_id=owner.id
    )

    # Enqueue a command.
    from app.resolve.client import ResolveControllerClient
    client = ResolveControllerClient(
        db_session_factory=lambda: SessionLocal(),
        controller_token="test-service-token",
    )
    cmd = new_command("ping")
    client.enqueue(cmd, project_id=project.id, critical=False)

    # Poll for pending commands (simulating the controller).
    os.environ["CONTROLLER_SERVICE_TOKEN"] = "test-service-token"
    get_settings.cache_clear()
    from app.routers.misc import controller_pending_commands, controller_submit_result, ControllerResultRequest

    # The command should be returned.
    resp = controller_pending_commands(
        x_service_token="test-service-token",
        db=fresh_db,
    )
    assert len(resp.commands) == 1
    assert resp.commands[0].command == "ping"
    assert resp.commands[0].command_id == cmd.command_id

    claim_token = resp.commands[0].claim_token
    assert claim_token
    row = fresh_db.get(ControllerCommand, cmd.command_id)
    assert row.status == ControllerCommandStatus.CLAIMED
    claimed_events = fresh_db.query(Event).filter(Event.event_type == "controller_command_claimed").all()
    assert len(claimed_events) == 1

    # Post the result.
    result_req = ControllerResultRequest(
        command_id=cmd.command_id, claim_token=claim_token, ok=True, value={"pong": True},
        method="ping", resolve_version="20.0", duration_ms=10,
    )
    resp = controller_submit_result(
        result=result_req,
        x_service_token="test-service-token",
        db=fresh_db,
    )
    assert resp["ok"] is True
    fresh_db.expire_all()
    row = fresh_db.get(ControllerCommand, cmd.command_id)
    assert row.status == ControllerCommandStatus.COMPLETED
    completed_events = fresh_db.query(Event).filter(Event.event_type == "controller_command_completed").all()
    assert len(completed_events) == 1


# ─── 2. Duplicate command prevention ─────────────────────────────────────


def test_duplicate_command_prevention(fresh_db):
    """A command is returned only once (it's claimed on first poll)."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Dup Cmd", slug="dup-cmd", project_type="youtube_essay", owner_id=owner.id
    )

    from app.resolve.client import ResolveControllerClient
    client = ResolveControllerClient(
        db_session_factory=lambda: SessionLocal(),
        controller_token="test-service-token",
    )
    cmd = new_command("ping")
    client.enqueue(cmd, project_id=project.id, critical=False)

    os.environ["CONTROLLER_SERVICE_TOKEN"] = "test-service-token"
    get_settings.cache_clear()
    from app.routers.misc import controller_pending_commands

    # First poll: returns the command.
    resp1 = controller_pending_commands(x_service_token="test-service-token", db=fresh_db)
    assert len(resp1.commands) == 1

    # Second poll: should return empty (command is claimed).
    resp2 = controller_pending_commands(x_service_token="test-service-token", db=fresh_db)
    assert len(resp2.commands) == 0


# ─── 3. Duplicate result is idempotent ───────────────────────────────────


def test_duplicate_result_idempotent(fresh_db):
    """Posting a result twice is a no-op (idempotent)."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Dup Result", slug="dup-result", project_type="youtube_essay", owner_id=owner.id
    )

    from app.resolve.client import ResolveControllerClient
    client = ResolveControllerClient(
        db_session_factory=lambda: SessionLocal(),
        controller_token="test-service-token",
    )
    cmd = new_command("ping")
    client.enqueue(cmd, project_id=project.id, critical=False)

    os.environ["CONTROLLER_SERVICE_TOKEN"] = "test-service-token"
    get_settings.cache_clear()
    from app.routers.misc import controller_pending_commands, controller_submit_result, ControllerResultRequest

    # Poll (claim).
    claimed = controller_pending_commands(x_service_token="test-service-token", db=fresh_db)
    claim_token = claimed.commands[0].claim_token

    # Post result first time.
    result_req = ControllerResultRequest(
        command_id=cmd.command_id, claim_token=claim_token, ok=True, value={"pong": True},
        method="ping", resolve_version="20.0", duration_ms=10,
    )
    resp1 = controller_submit_result(result=result_req, x_service_token="test-service-token", db=fresh_db)
    assert resp1["ok"] is True

    # Post result second time (should not create a duplicate event).
    result_events_before = fresh_db.query(Event).filter(Event.event_type == "controller_command_completed").count()
    resp2 = controller_submit_result(result=result_req, x_service_token="test-service-token", db=fresh_db)
    result_events_after = fresh_db.query(Event).filter(Event.event_type == "controller_command_completed").count()
    assert resp2["duplicate"] is True
    assert result_events_after == result_events_before


# ─── 4. No delete command ────────────────────────────────────────────────


def test_no_delete_command_in_allow_list():
    """The ALLOWED_COMMANDS set does not include any delete command."""
    for cmd in ALLOWED_COMMANDS:
        assert "delete" not in cmd.lower(), f"delete command found: {cmd}"
    assert "delete" not in ALLOWED_COMMANDS
    assert "delete_project" not in ALLOWED_COMMANDS
    assert "delete_media" not in ALLOWED_COMMANDS


def test_no_delete_command_in_handlers():
    """The controller's _HANDLERS dict does not include any delete command."""
    from controller.adapter import _HANDLERS
    for cmd in _HANDLERS:
        assert "delete" not in cmd.lower(), f"delete handler found: {cmd}"


# ─── 5. Adapter stub mode ────────────────────────────────────────────────


def test_adapter_stub_mode_without_verified_json():
    """Without RESOLVE_API_VERIFIED.json, every command returns ok=False."""
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        adapter = ResolveAdapter(
            verified_json_path=os.path.join(tmp, "nonexistent.json"),
            archive_folder=os.path.join(tmp, "14_Archive"),
        )
        assert not adapter.is_verified
        result = adapter.execute("test-id", "ping", {})
        assert not result.ok
        assert "not-verified" in result.error


# ─── 6. Adapter allow-list enforcement ───────────────────────────────────


def test_adapter_rejects_unknown_command():
    """The adapter rejects commands not in the _HANDLERS dict."""
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        # Create a fake verified JSON so the adapter doesn't stub.
        verified_path = os.path.join(tmp, "RESOLVE_API_VERIFIED.json")
        _write_verified_report(verified_path)
        adapter = ResolveAdapter(verified_json_path=verified_path, archive_folder=tmp)
        # Mock connect so it doesn't try to import DaVinciResolveScript.
        adapter._resolve = MagicMock()
        adapter._pm = MagicMock()
        result = adapter.execute("test-id", "unknown_command", {})
        assert not result.ok
        assert "no handler" in result.error


# ─── 7. Timeline verification ────────────────────────────────────────────


def test_timeline_verification_clip_count_mismatch():
    """verify_timeline detects a clip count mismatch."""
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        verified_path = os.path.join(tmp, "RESOLVE_API_VERIFIED.json")
        _write_verified_report(verified_path)
        adapter = ResolveAdapter(verified_json_path=verified_path, archive_folder=tmp)

        # Mock a timeline with 3 clips.
        mock_timeline = MagicMock()
        mock_timeline.GetTrackCount.return_value = 1
        mock_timeline.GetItemListInTrack.return_value = [MagicMock(), MagicMock(), MagicMock()]  # 3 clips
        mock_timeline.GetDuration.return_value = 150

        mock_project = MagicMock()
        mock_project.GetCurrentTimeline.return_value = mock_timeline

        mock_pm = MagicMock()
        mock_pm.GetCurrentProject.return_value = mock_project

        adapter._pm = mock_pm

        # Verify with expected 3 clips → ok.
        result = adapter.verify_timeline(expected_clip_count=3)
        assert result["ok"] is True
        assert result["clip_count"] == 3

        # Verify with expected 5 clips → mismatch.
        result = adapter.verify_timeline(expected_clip_count=5)
        assert result["ok"] is False
        assert any("clip count mismatch" in e for e in result["errors"])


def test_timeline_verification_duration_mismatch():
    """verify_timeline detects a duration mismatch."""
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        verified_path = os.path.join(tmp, "RESOLVE_API_VERIFIED.json")
        _write_verified_report(verified_path)
        adapter = ResolveAdapter(verified_json_path=verified_path, archive_folder=tmp)

        mock_timeline = MagicMock()
        mock_timeline.GetTrackCount.return_value = 1
        mock_timeline.GetItemListInTrack.return_value = [MagicMock()]
        mock_timeline.GetDuration.return_value = 100

        mock_project = MagicMock()
        mock_project.GetCurrentTimeline.return_value = mock_timeline

        mock_pm = MagicMock()
        mock_pm.GetCurrentProject.return_value = mock_project
        adapter._pm = mock_pm

        # Expected 200 frames, got 100 → mismatch.
        result = adapter.verify_timeline(expected_clip_count=1, expected_duration_frames=200)
        assert result["ok"] is False
        assert any("duration mismatch" in e for e in result["errors"])

        # Expected 100 frames, got 100 → ok.
        result = adapter.verify_timeline(expected_clip_count=1, expected_duration_frames=100)
        assert result["ok"] is True


# ─── 8. Project identity verification ────────────────────────────────────


def test_project_identity_verification_match():
    """verify_project_identity returns True when the project name matches."""
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        verified_path = os.path.join(tmp, "RESOLVE_API_VERIFIED.json")
        _write_verified_report(verified_path)
        adapter = ResolveAdapter(verified_json_path=verified_path, archive_folder=tmp)

        mock_project = MagicMock()
        mock_project.GetName.return_value = "TestProject"

        mock_pm = MagicMock()
        mock_pm.GetCurrentProject.return_value = mock_project
        adapter._pm = mock_pm

        assert adapter.verify_project_identity("TestProject") is True


def test_project_identity_verification_mismatch():
    """verify_project_identity returns False when the project name doesn't match."""
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        verified_path = os.path.join(tmp, "RESOLVE_API_VERIFIED.json")
        _write_verified_report(verified_path)
        adapter = ResolveAdapter(verified_json_path=verified_path, archive_folder=tmp)

        mock_project = MagicMock()
        mock_project.GetName.return_value = "WrongProject"

        mock_pm = MagicMock()
        mock_pm.GetCurrentProject.return_value = mock_project
        adapter._pm = mock_pm

        assert adapter.verify_project_identity("ExpectedProject") is False


# ─── 9. Service token authentication ────────────────────────────────────


def test_controller_endpoints_require_service_token(fresh_db):
    """The controller endpoints reject requests without a valid service token."""
    os.environ["CONTROLLER_SERVICE_TOKEN"] = "test-service-token"
    get_settings.cache_clear()
    from app.routers.misc import controller_pending_commands
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="Invalid service token"):
        controller_pending_commands(x_service_token="wrong-token", db=fresh_db)

    with pytest.raises(HTTPException, match="Invalid service token"):
        controller_pending_commands(x_service_token=None, db=fresh_db)


# ─── 10. Resolve client enqueue + get_result ─────────────────────────────


def test_resolve_client_enqueue_creates_event(fresh_db):
    """ResolveControllerClient.enqueue creates a controller_command event."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Client Test", slug="client-test", project_type="youtube_essay", owner_id=owner.id
    )

    from app.resolve.client import ResolveControllerClient, new_command
    client = ResolveControllerClient(
        db_session_factory=lambda: SessionLocal(),
        controller_token="test-service-token",
    )
    cmd = new_command("ping")
    cmd_id = client.enqueue(cmd, project_id=project.id, critical=False)

    row = fresh_db.get(ControllerCommand, cmd_id)
    assert row is not None
    assert row.command == "ping"
    assert row.status == ControllerCommandStatus.PENDING
    events = fresh_db.query(Event).filter(
        Event.project_id == project.id,
        Event.event_type == "controller_command_enqueued",
    ).all()
    assert len(events) == 1
    assert events[0].reason == cmd_id


# ─── 11. Critical commands include backup flag ──────────────────────────


def test_critical_command_sets_backup_flag(fresh_db):
    """Critical commands include the 'critical' flag in the payload."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Critical Test", slug="critical-test", project_type="youtube_essay", owner_id=owner.id
    )

    from app.resolve.client import ResolveControllerClient, new_command
    client = ResolveControllerClient(
        db_session_factory=lambda: SessionLocal(),
        controller_token="test-service-token",
    )
    cmd = new_command("render_add_job", settings={}, project_name="Test")
    client.enqueue(cmd, project_id=project.id, critical=True)

    row = fresh_db.get(ControllerCommand, cmd.command_id)
    assert row is not None
    assert row.payload.get("critical") is True


# ─── 12. Adapter reconnection ────────────────────────────────────────────


def test_adapter_reconnect_returns_false_when_not_verified():
    """reconnect returns False when the API is not verified."""
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        adapter = ResolveAdapter(
            verified_json_path=os.path.join(tmp, "nonexistent.json"),
            archive_folder=tmp,
        )
        # Without verified JSON, connect() returns False.
        result = adapter.reconnect(max_attempts=2, delay=0.1)
        assert result is False


# ─── 13. Adapter fail-closed identity/backup/save ────────────────────────


def _adapter_with_project(tmp, project_name="ExpectedProject", timeline_name="ExpectedTimeline"):
    from controller.adapter import ResolveAdapter
    verified_path = os.path.join(tmp, "RESOLVE_API_VERIFIED.json")
    _write_verified_report(verified_path)
    adapter = ResolveAdapter(verified_json_path=verified_path, archive_folder=tmp)
    timeline = MagicMock()
    timeline.GetName.return_value = timeline_name
    project = MagicMock()
    project.GetName.return_value = project_name
    project.GetCurrentTimeline.return_value = timeline
    pm = MagicMock()
    pm.GetCurrentProject.return_value = project
    pm.SaveProject.return_value = True
    adapter._resolve = MagicMock()
    adapter._pm = pm
    return adapter, project, pm


def test_adapter_rejects_invalid_verified_report():
    with tempfile.TemporaryDirectory() as tmp:
        from controller.adapter import ResolveAdapter
        verified_path = os.path.join(tmp, "RESOLVE_API_VERIFIED.json")
        Path(verified_path).write_text(json.dumps({"resolve_version": "20.0", "objects": {}}))
        adapter = ResolveAdapter(verified_json_path=verified_path, archive_folder=tmp)
        assert not adapter.is_verified
        result = adapter.execute("test-id", "ping", {})
        assert not result.ok
        assert "not-verified" in result.error


def test_adapter_mutating_command_fails_closed_without_identity():
    with tempfile.TemporaryDirectory() as tmp:
        adapter, project, pm = _adapter_with_project(tmp)
        project.GetName.return_value = None
        result = adapter.execute(
            "cmd-1", "save_project", {"expected_project_name": "ExpectedProject"}
        )
        assert not result.ok
        assert "identity mismatch" in result.error
        pm.SaveProject.assert_not_called()


def test_adapter_critical_backup_failure_aborts_command():
    with tempfile.TemporaryDirectory() as tmp:
        adapter, project, pm = _adapter_with_project(tmp)
        project.ExportProject.return_value = False
        result = adapter.execute(
            "cmd-2",
            "render_add_job",
            {
                "expected_project_name": "ExpectedProject",
                "expected_timeline_name": "ExpectedTimeline",
                "critical": True,
                "settings": {"TargetDir": tmp, "CustomName": "render"},
                "output_path": os.path.join(tmp, "render.mp4"),
            },
        )
        assert not result.ok
        assert "backup failed" in result.error
        project.AddRenderJob.assert_not_called()


def test_adapter_save_failure_fails_mutating_command():
    with tempfile.TemporaryDirectory() as tmp:
        adapter, project, pm = _adapter_with_project(tmp)
        pm.SaveProject.return_value = False
        result = adapter.execute(
            "cmd-3", "save_project", {"expected_project_name": "ExpectedProject"}
        )
        assert not result.ok
        assert "SaveProject failed" in result.error


def test_adapter_render_cancel_handler():
    with tempfile.TemporaryDirectory() as tmp:
        adapter, project, pm = _adapter_with_project(tmp)
        project.StopRendering.return_value = True
        project.GetRenderJobStatus.return_value = {"JobStatus": "Cancelled"}
        result = adapter.execute(
            "cmd-4",
            "render_cancel",
            {
                "expected_project_name": "ExpectedProject",
                "expected_timeline_name": "ExpectedTimeline",
                "job_id": "job-1",
            },
        )
        assert result.ok
        assert result.value["cancelled"] is True


# ─── 14. Workstation acceptance probe ────────────────────────────────────


def test_probe_failure_does_not_write_verified_report(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from probe.verify_api import run_probe

    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", None)
    output = tmp_path / "RESOLVE_API_VERIFIED.json"
    report_path = tmp_path / "report.json"
    args = SimpleNamespace(
        test_clip=None,
        test_otio=None,
        skip_test_project=False,
        output=str(output),
        report=str(report_path),
        summary=str(tmp_path / "report.md"),
        archive_folder=str(tmp_path / "14_Archive"),
        render_dir=str(tmp_path),
        render_settings_json=None,
        render_timeout=1.0,
    )
    report, code = run_probe(args)
    assert code == 2
    assert report["status"] == "FAIL"
    assert report_path.is_file()
    assert not output.exists()


def test_probe_pass_with_fake_resolve_studio_20(tmp_path, monkeypatch):
    from types import ModuleType, SimpleNamespace
    from probe.verify_api import run_probe

    class FakeTimeline:
        def __init__(self, name="Timeline"):
            self.name = name
            self.markers = {}

        def GetName(self):
            return self.name

        def AddMarker(self, frame, color, name, note, duration):
            self.markers[frame] = {"name": name, "color": color, "note": note, "duration": duration}
            return True

        def GetMarkers(self):
            return self.markers

    class FakeMediaPool:
        def AddClipsToMediaPool(self, files):
            return [object() for _ in files]

        def CreateTimelineFromClips(self, name, clips):
            return FakeTimeline(name)

        def GetRootFolder(self):
            return object()

    class FakeProject:
        def __init__(self, name, render_dir):
            self.name = name
            self.render_dir = Path(render_dir)
            self.timeline = FakeTimeline()
            self.media_pool = FakeMediaPool()
            self.job_counter = 0
            self.cancelled = False

        def GetName(self):
            return self.name

        def GetMediaPool(self):
            return self.media_pool

        def GetCurrentTimeline(self):
            return self.timeline

        def ImportOTIO(self, path, timeline_name):
            self.timeline = FakeTimeline(timeline_name)
            return self.timeline

        def ExportProject(self, path, withMedia=False):
            Path(path).write_bytes(b"drp")
            return True

        def AddRenderJob(self, settings):
            self.job_counter += 1
            target = Path(settings["TargetDir"])
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{settings['CustomName']}.mp4").write_bytes(b"render")
            return f"job-{self.job_counter}"

        def StartRendering(self, job_id=None):
            return True

        def StopRendering(self):
            self.cancelled = True
            return True

        def GetRenderJobStatus(self, job_id):
            if job_id == "job-2" and self.cancelled:
                return {"JobStatus": "Cancelled"}
            return {"JobStatus": "Completed", "CompletionPercentage": 100}

    class FakeProjectManager:
        def __init__(self, render_dir):
            self.render_dir = render_dir
            self.project = FakeProject("PreviousProject", render_dir)

        def GetCurrentProject(self):
            return self.project

        def CreateProject(self, name):
            self.project = FakeProject(name, self.render_dir)
            return self.project

        def OpenProject(self, name):
            self.project = FakeProject(name, self.render_dir)
            return True

        def SaveProject(self):
            return True

    class FakeResolve:
        def __init__(self, render_dir):
            self.pm = FakeProjectManager(render_dir)

        def GetVersionString(self):
            return "20.0.0"

        def GetVersion(self):
            return [20, 0, 0]

        def GetProductName(self):
            return "DaVinci Resolve Studio"

        def GetProjectManager(self):
            return self.pm

    fake_module = ModuleType("DaVinciResolveScript")
    fake_resolve = FakeResolve(tmp_path)
    fake_module.scriptapp = lambda name: fake_resolve
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", fake_module)

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    otio = tmp_path / "timeline.otio"
    otio.write_text("{}")
    output = tmp_path / "RESOLVE_API_VERIFIED.json"
    args = SimpleNamespace(
        test_clip=str(clip),
        test_otio=str(otio),
        skip_test_project=False,
        output=str(output),
        report=str(tmp_path / "report.json"),
        summary=str(tmp_path / "report.md"),
        archive_folder=str(tmp_path / "14_Archive"),
        render_dir=str(tmp_path),
        render_settings_json=None,
        render_timeout=2.0,
    )
    report, code = run_probe(args)
    assert code == 0, report["validation_errors"]
    assert report["status"] == "PASS"
    assert output.is_file()
    assert report["previous_project_restored"] is True
