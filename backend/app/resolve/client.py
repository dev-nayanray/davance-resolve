"""Resolve Controller — backend-side client.

This module talks to the editing workstation's Resolve Controller service
over HTTPS. The editing workstation polls the backend for commands; this
client dispatches commands to the controller's job queue.

Architecture (from the system prompt):
  - The editing workstation does NOT expose an inbound port.
  - The controller polls the backend over HTTPS with a service token.
  - The controller runs one Resolve command at a time.
  - The controller has an allow-list of commands (no delete).
  - The controller takes a .drp backup before critical ops.

This module (the backend-side client) is used by A01 to enqueue Resolve
commands (e.g. "create timeline from this OTIO file"). The actual execution
happens on the editing workstation via the controller's poll.

Phase 3: the client is fully implemented; the controller package (shipped
as `resolve_controller/` at the repo root) runs on the editing workstation.
Both halves ship together; they communicate via a small JSON contract.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger


# ─── Command types ────────────────────────────────────────────────────────

# The allow-list of commands the controller will accept. The controller
# rejects any command not in this list (defense in depth; the controller
# also has its own allow-list generated from RESOLVE_API_VERIFIED.json).
ALLOWED_COMMANDS = {
    "ping",                       # health check
    "open_project",              # open an existing project by name
    "create_project",             # create a new project by name
    "save_project",               # save the current project
    "export_drp",                 # export a .drp backup
    "import_media",               # import media files into the media pool
    "create_bin",                 # create a bin (folder) in the media pool
    "import_otio",                # import an OTIO file as a timeline
    "create_timeline_from_clips", # fallback: create a timeline clip-by-clip
    "add_marker",                 # add a marker at a frame
    "apply_lut",                  # apply a LUT to a clip (TEST PROJECT ONLY)
    "render_add_job",             # add a render job
    "render_start",               # start the render queue
    "render_status",              # poll render status
    "close_project",              # close the current project
    "audio_cleanup",              # Gap D: ffmpeg afftdn + loudnorm on copies (file-based)
    "render_proxy",               # Gap E: ffmpeg 720p H.264 proxy (file-based)
    "validate_template",          # Task 05: validate a Fusion template in a test project
    "insert_title",               # Task 05: insert a Fusion title/lower third into the timeline
    "apply_cdl",                  # Task 05: apply CDL values to a clip
    # NO delete commands. NO publish commands. NO creative automation beyond the above.
}


class ResolveCommandError(Exception):
    """Raised for invalid command construction."""


@dataclass
class ResolveCommand:
    """A command to be executed by the Resolve Controller on the editing workstation."""

    command_id: str
    command: str
    payload: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.command not in ALLOWED_COMMANDS:
            raise ResolveCommandError(f"command {self.command!r} not in allow-list")

    def to_dict(self) -> Dict[str, Any]:
        return {"command_id": self.command_id, "command": self.command, "payload": self.payload}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ResolveCommand":
        return cls(command_id=d["command_id"], command=d["command"], payload=d.get("payload", {}))


# ─── Result type ───────────────────────────────────────────────────────────


@dataclass
class ResolveResult:
    """The result of a Resolve command. Mirrors the controller's response."""

    command_id: str
    ok: bool
    value: Optional[Any] = None
    error: Optional[str] = None
    method: Optional[str] = None
    resolve_version: Optional[str] = None
    duration_ms: int = 0
    timestamp: str = ""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ResolveResult":
        return cls(
            command_id=d["command_id"],
            ok=d.get("ok", False),
            value=d.get("value"),
            error=d.get("error"),
            method=d.get("method"),
            resolve_version=d.get("resolve_version"),
            duration_ms=d.get("duration_ms", 0),
            timestamp=d.get("timestamp", ""),
        )


# ─── Backend-side client ─────────────────────────────────────────────────


def new_command(command: str, **payload: Any) -> ResolveCommand:
    """Construct a new Resolve command with a fresh UUID."""
    return ResolveCommand(command_id=str(uuid.uuid4()), command=command, payload=payload)


class ResolveControllerClient:
    """Backend-side client. Enqueues commands and polls for results.

    Phase 3: the command/result exchange is via the `controller_jobs` and
    `controller_results` Redis lists (so the backend and the controller don't
    need a direct network connection — the controller polls the backend, and
    the backend writes commands to Redis for the controller to pick up).

    A simpler Phase 3 implementation (used here) stores commands in the
    `events` table (with `event_type='controller_command'`) and results in
    `events` (with `event_type='controller_result'`). The controller polls
    `/controller/pending_commands` (added in the controller router) and posts
    results to `/controller/result` (also added in the controller router).
    """

    def __init__(self, db_session_factory, controller_token: str):
        # db_session_factory: a callable that returns a DB session.
        self._db_session_factory = db_session_factory
        self._token = controller_token

    def enqueue(self, command: ResolveCommand, project_id: str, critical: bool = False) -> str:
        """Enqueue a command for the controller. Returns the command_id.

        If `critical` is True, the controller will take a .drp backup before
        executing the command (the controller enforces this).
        """
        from app.db.models import Event
        from datetime import datetime, timezone

        db = self._db_session_factory()
        try:
            payload = dict(command.payload)
            if critical:
                payload["critical"] = True
            # Store the command with the (possibly modified) payload.
            stored = {"command_id": command.command_id, "command": command.command, "payload": payload}
            db.add(
                Event(
                    project_id=project_id,
                    event_type="controller_command",
                    to_state=command.command,
                    reason=json.dumps(stored),
                    by="backend",
                )
            )
            db.commit()
            logger.info(f"enqueued Resolve command {command.command} (id={command.command_id})")
            return command.command_id
        finally:
            db.close()

    def get_result(self, command_id: str, timeout_seconds: int = 300) -> Optional[ResolveResult]:
        """Poll for a command's result. Returns None on timeout."""
        from app.db.models import Event

        deadline = time.monotonic() + timeout_seconds
        db = self._db_session_factory()
        try:
            while time.monotonic() < deadline:
                # Look for a controller_result event with the command_id.
                results = (
                    db.query(Event)
                    .filter(Event.event_type == "controller_result")
                    .order_by(Event.created_at.desc())
                    .limit(50)
                    .all()
                )
                for r in results:
                    try:
                        d = json.loads(r.reason)
                        if d.get("command_id") == command_id:
                            return ResolveResult.from_dict(d)
                    except (json.JSONDecodeError, KeyError):
                        continue
                time.sleep(2)
            return None
        finally:
            db.close()
