"""Resolve Controller backend client and reliable command outbox.

The editing workstation polls the backend over HTTPS; it does not expose
an inbound port. Commands are stored in ``controller_commands`` with an
idempotency key, atomic claim token, lease, attempt count, and exact
result correlation. ``events`` remains an append-only audit log and is no
longer mutated to represent queue state.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

from loguru import logger
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import ControllerCommand, ControllerCommandStatus, Event


ALLOWED_COMMANDS = {
    "ping",
    "open_project",
    "create_project",
    "save_project",
    "export_drp",
    "import_media",
    "create_bin",
    "import_otio",
    "open_timeline",
    "create_timeline_from_clips",
    "add_marker",
    "add_markers",
    "apply_lut",
    "apply_grade",
    "place_audio",
    "place_graphics",
    "place_mix",
    "render_add_job",
    "render_start",
    "render_status",
    "render_cancel",
    "close_project",
    "audio_cleanup",
    "render_proxy",
    "validate_template",
    "insert_title",
    "apply_cdl",
    # Photo page (Phase 10).
    "photo_album",
    "photo_apply",
    "photo_preview",
    "photo_export",
    "photo_export_status",
    # No delete or publish commands.
}

# Commands that mutate Resolve/project state and therefore require exact
# project identity verification in the controller adapter.
MUTATING_COMMANDS = ALLOWED_COMMANDS - {"ping", "render_status", "validate_template", "photo_preview",
                                        "photo_export_status"}


class ResolveCommandError(Exception):
    """Raised for invalid command construction or protocol state."""


@dataclass
class ResolveCommand:
    command_id: str
    command: str
    payload: Dict[str, Any] = field(default_factory=dict)
    idempotency_key: Optional[str] = None

    def __post_init__(self) -> None:
        if self.command not in ALLOWED_COMMANDS:
            raise ResolveCommandError(f"command {self.command!r} not in allow-list")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command_id": self.command_id,
            "command": self.command,
            "payload": self.payload,
            "idempotency_key": self.idempotency_key,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ResolveCommand":
        return cls(
            command_id=d["command_id"],
            command=d["command"],
            payload=d.get("payload", {}),
            idempotency_key=d.get("idempotency_key"),
        )


@dataclass
class ResolveResult:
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
            ok=bool(d.get("ok", False)),
            value=d.get("value"),
            error=d.get("error"),
            method=d.get("method"),
            resolve_version=d.get("resolve_version"),
            duration_ms=int(d.get("duration_ms", 0) or 0),
            timestamp=d.get("timestamp", ""),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command_id": self.command_id,
            "ok": self.ok,
            "value": self.value,
            "error": self.error,
            "method": self.method,
            "resolve_version": self.resolve_version,
            "duration_ms": self.duration_ms,
            "timestamp": self.timestamp,
        }


def new_command(
    command: str,
    *,
    idempotency_key: Optional[str] = None,
    **payload: Any,
) -> ResolveCommand:
    return ResolveCommand(
        command_id=str(uuid.uuid4()),
        command=command,
        payload=payload,
        idempotency_key=idempotency_key,
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _audit(
    db: Session,
    *,
    project_id: Optional[str],
    task_id: Optional[str],
    event_type: str,
    from_state: Optional[str],
    to_state: Optional[str],
    by: str,
    reason: str,
) -> None:
    db.add(
        Event(
            project_id=project_id,
            task_id=task_id,
            event_type=event_type,
            from_state=from_state,
            to_state=to_state,
            by=by,
            reason=reason,
        )
    )


def enqueue_command(
    db: Session,
    command: ResolveCommand,
    *,
    project_id: Optional[str],
    critical: bool = False,
    task_id: Optional[str] = None,
    render_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
) -> str:
    """Insert one command or return the existing idempotent command ID."""
    key = idempotency_key or command.idempotency_key
    if key:
        existing = (
            db.query(ControllerCommand)
            .filter(ControllerCommand.idempotency_key == key)
            .first()
        )
        if existing is not None:
            return existing.id
    payload = dict(command.payload)
    if critical:
        payload["critical"] = True
    row = ControllerCommand(
        id=command.command_id,
        project_id=project_id,
        task_id=task_id,
        render_id=render_id,
        command=command.command,
        payload=payload,
        status=ControllerCommandStatus.PENDING,
        idempotency_key=key,
    )
    db.add(row)
    _audit(
        db,
        project_id=project_id,
        task_id=task_id,
        event_type="controller_command_enqueued",
        from_state=None,
        to_state=ControllerCommandStatus.PENDING.value,
        by="backend",
        reason=command.command_id,
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if key:
            existing = (
                db.query(ControllerCommand)
                .filter(ControllerCommand.idempotency_key == key)
                .first()
            )
            if existing is not None:
                return existing.id
        raise
    logger.info(f"enqueued Resolve command {command.command} (id={command.command_id})")
    return command.command_id


def claim_next_command(
    db: Session,
    *,
    controller_id: str = "resolve-controller",
    lease_seconds: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically claim the oldest pending command for one controller."""
    settings = get_settings()
    lease = settings.CONTROLLER_COMMAND_LEASE_SECONDS if lease_seconds is None else lease_seconds
    candidate_ids = [
        row[0]
        for row in db.query(ControllerCommand.id)
        .filter(ControllerCommand.status == ControllerCommandStatus.PENDING)
        .order_by(ControllerCommand.created_at.asc(), ControllerCommand.id.asc())
        .limit(50)
        .all()
    ]
    db.rollback()
    for command_id in candidate_ids:
        now = _utcnow()
        claim_token = uuid.uuid4().hex
        stmt = (
            update(ControllerCommand)
            .where(
                ControllerCommand.id == command_id,
                ControllerCommand.status == ControllerCommandStatus.PENDING,
            )
            .values(
                status=ControllerCommandStatus.CLAIMED,
                claimed_by=controller_id,
                claim_token=claim_token,
                claimed_at=now,
                lease_expires_at=now + timedelta(seconds=lease),
                attempt_count=ControllerCommand.attempt_count + 1,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        result = db.execute(stmt)
        if result.rowcount != 1:
            db.rollback()
            continue
        db.expire_all()
        row = db.get(ControllerCommand, command_id)
        _audit(
            db,
            project_id=row.project_id,
            task_id=row.task_id,
            event_type="controller_command_claimed",
            from_state=ControllerCommandStatus.PENDING.value,
            to_state=ControllerCommandStatus.CLAIMED.value,
            by=controller_id,
            reason=command_id,
        )
        db.commit()
        return {
            "command_id": row.id,
            "command": row.command,
            "payload": row.payload or {},
            "claim_token": claim_token,
            "attempt_count": row.attempt_count,
            "lease_expires_at": row.lease_expires_at.isoformat() if row.lease_expires_at else None,
        }
    return None


def submit_command_result(
    db: Session,
    result: ResolveResult,
    *,
    claim_token: Optional[str],
    controller_id: str = "resolve-controller",
) -> Dict[str, Any]:
    """Record a result for exactly one claimed command.

    Duplicate submission with the same claim token is idempotent. Unknown
    commands and wrong tokens are rejected; a result can never complete a
    different command merely because it is oldest.
    """
    row = db.get(ControllerCommand, result.command_id)
    if row is None:
        raise LookupError(f"unknown controller command {result.command_id}")
    if not claim_token or row.claim_token != claim_token:
        raise PermissionError("controller command claim token mismatch")
    if row.status in {ControllerCommandStatus.COMPLETED, ControllerCommandStatus.FAILED}:
        return {"ok": True, "duplicate": True, "command_id": row.id, "status": row.status.value}
    if row.status != ControllerCommandStatus.CLAIMED:
        raise ResolveCommandError(
            f"controller command {row.id} is {row.status.value}, not CLAIMED"
        )

    now = _utcnow()
    new_status = (
        ControllerCommandStatus.COMPLETED if result.ok else ControllerCommandStatus.FAILED
    )
    result_dict = result.to_dict()
    if not result_dict.get("timestamp"):
        result_dict["timestamp"] = now.isoformat()
    stmt = (
        update(ControllerCommand)
        .where(
            ControllerCommand.id == result.command_id,
            ControllerCommand.status == ControllerCommandStatus.CLAIMED,
            ControllerCommand.claim_token == claim_token,
        )
        .values(
            status=new_status,
            result=result_dict,
            error=result.error,
            lease_expires_at=None,
            completed_at=now,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    update_result = db.execute(stmt)
    if update_result.rowcount != 1:
        db.rollback()
        refreshed = db.get(ControllerCommand, result.command_id)
        if refreshed is not None and refreshed.status in {
            ControllerCommandStatus.COMPLETED,
            ControllerCommandStatus.FAILED,
        } and refreshed.claim_token == claim_token:
            return {
                "ok": True,
                "duplicate": True,
                "command_id": refreshed.id,
                "status": refreshed.status.value,
            }
        raise ResolveCommandError("controller command result could not be recorded")
    _audit(
        db,
        project_id=row.project_id,
        task_id=row.task_id,
        event_type="controller_command_completed" if result.ok else "controller_command_failed",
        from_state=ControllerCommandStatus.CLAIMED.value,
        to_state=new_status.value,
        by=controller_id,
        reason=result.command_id,
    )
    db.commit()
    return {"ok": True, "duplicate": False, "command_id": row.id, "status": new_status.value}


class ResolveControllerClient:
    """Backend-side client using a session factory for short transactions."""

    def __init__(
        self,
        db_session_factory: Callable[[], Session],
        controller_token: str = "",
    ):
        self._db_session_factory = db_session_factory
        self._token = controller_token

    def enqueue(
        self,
        command: ResolveCommand,
        project_id: Optional[str] = None,
        critical: bool = False,
        *,
        task_id: Optional[str] = None,
        render_id: Optional[int] = None,
        idempotency_key: Optional[str] = None,
    ) -> str:
        db = self._db_session_factory()
        try:
            return enqueue_command(
                db,
                command,
                project_id=project_id,
                critical=critical,
                task_id=task_id,
                render_id=render_id,
                idempotency_key=idempotency_key,
            )
        finally:
            db.close()

    def get_command_status(self, command_id: str) -> Optional[Dict[str, Any]]:
        db = self._db_session_factory()
        try:
            row = db.get(ControllerCommand, command_id)
            if row is None:
                return None
            return {
                "command_id": row.id,
                "command": row.command,
                "status": row.status.value,
                "attempt_count": row.attempt_count,
                "claimed_by": row.claimed_by,
                "lease_expires_at": row.lease_expires_at.isoformat() if row.lease_expires_at else None,
                "result": row.result,
                "error": row.error,
            }
        finally:
            db.close()

    def get_result(
        self,
        command_id: str,
        timeout_seconds: float = 300,
        poll_interval_seconds: float = 1.0,
    ) -> Optional[ResolveResult]:
        """Poll exact command result; return None only on timeout/unknown."""
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        while True:
            db = self._db_session_factory()
            try:
                row = db.get(ControllerCommand, command_id)
                if row is None:
                    return None
                if row.status in {
                    ControllerCommandStatus.COMPLETED,
                    ControllerCommandStatus.FAILED,
                    ControllerCommandStatus.EXPIRED,
                }:
                    if row.result:
                        return ResolveResult.from_dict(row.result)
                    return ResolveResult(
                        command_id=row.id,
                        ok=row.status == ControllerCommandStatus.COMPLETED,
                        error=row.error or (
                            "controller command lease expired; execution outcome ambiguous"
                            if row.status == ControllerCommandStatus.EXPIRED
                            else None
                        ),
                    )
            finally:
                db.close()
            if time.monotonic() >= deadline:
                return None
            time.sleep(min(poll_interval_seconds, max(0.0, deadline - time.monotonic())))

    def wait_result(
        self,
        command_id: str,
        *,
        timeout_seconds: float,
        poll_interval_seconds: float = 1.0,
        description: str = "Resolve command",
    ) -> ResolveResult:
        result = self.get_result(
            command_id,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
        if result is None:
            status = self.get_command_status(command_id)
            state = status["status"] if status else "UNKNOWN"
            raise TimeoutError(
                f"{description} {command_id} was not acknowledged within "
                f"{timeout_seconds:g}s (state={state})"
            )
        return result
