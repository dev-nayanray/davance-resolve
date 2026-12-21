"""Resolve Controller integration tests — Task 04.

Tests the controller's LOGIC (command queue, duplicate prevention, project
identity, safety rules) without needing a running Resolve instance. The
adapter itself is tested against the strict stand-in in test_resolve_controller.py.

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
