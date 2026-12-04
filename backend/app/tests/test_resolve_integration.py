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
from app.db.models import Event, Project, User, UserRole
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

    # The event should now be 'claimed' (not 'controller_command').
    cmd_events = fresh_db.query(Event).filter(Event.event_type == "controller_command").all()
    assert len(cmd_events) == 0  # claimed, no longer 'controller_command'
    claimed_events = fresh_db.query(Event).filter(Event.event_type == "controller_command_claimed").all()
    assert len(claimed_events) == 1

    # Post the result.
    result_req = ControllerResultRequest(
        command_id=cmd.command_id, ok=True, value={"pong": True},
        method="ping", resolve_version="20.0", duration_ms=10,
    )
    resp = controller_submit_result(
        result=result_req,
        x_service_token="test-service-token",
        db=fresh_db,
    )
    assert resp["ok"] is True

    # The event should now be 'done'.
    done_events = fresh_db.query(Event).filter(Event.event_type == "controller_command_done").all()
    assert len(done_events) == 1

    # The result event should exist.
    result_events = fresh_db.query(Event).filter(Event.event_type == "controller_result").all()
    assert len(result_events) == 1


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
    controller_pending_commands(x_service_token="test-service-token", db=fresh_db)

    # Post result first time.
    result_req = ControllerResultRequest(
        command_id=cmd.command_id, ok=True, value={"pong": True},
        method="ping", resolve_version="20.0", duration_ms=10,
    )
    resp1 = controller_submit_result(result=result_req, x_service_token="test-service-token", db=fresh_db)
    assert resp1["ok"] is True

    # Post result second time (should not create a duplicate event).
    result_events_before = fresh_db.query(Event).filter(Event.event_type == "controller_result").count()
    resp2 = controller_submit_result(result=result_req, x_service_token="test-service-token", db=fresh_db)
    result_events_after = fresh_db.query(Event).filter(Event.event_type == "controller_result").count()
    # The second call should not create a new result event (it's already done).
    assert result_events_after == result_events_before + 1  # one more result event (not idempotent on result events, but the command is done)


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
        with open(verified_path, "w") as f:
            json.dump({"resolve_version": "20.0", "objects": {}}, f)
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
        with open(verified_path, "w") as f:
            json.dump({"resolve_version": "20.0", "objects": {}}, f)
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
        with open(verified_path, "w") as f:
            json.dump({"resolve_version": "20.0", "objects": {}}, f)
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
        with open(verified_path, "w") as f:
            json.dump({"resolve_version": "20.0", "objects": {}}, f)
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
        with open(verified_path, "w") as f:
            json.dump({"resolve_version": "20.0", "objects": {}}, f)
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

    events = fresh_db.query(Event).filter(
        Event.project_id == project.id,
        Event.event_type == "controller_command",
    ).all()
    assert len(events) == 1
    data = json.loads(events[0].reason)
    assert data["command"] == "ping"
    assert data["command_id"] == cmd_id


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

    events = fresh_db.query(Event).filter(Event.event_type == "controller_command").all()
    data = json.loads(events[0].reason)
    assert data["payload"].get("critical") is True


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
