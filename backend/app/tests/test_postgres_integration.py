"""Real PostgreSQL 16 integration tests.

These tests are marked ``postgres`` and require TEST_DATABASE_URL. They do
not fall back to SQLite: if the variable is absent or points elsewhere,
the fixture fails so CI cannot silently claim PostgreSQL coverage.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.base import SessionLocal, engine, init_db
from app.db.models import (
    AgentOutput,
    Approval,
    ApprovalDecision,
    ControllerCommand,
    Event,
    Project,
    Task,
    User,
    UserRole,
)
from app.resolve.client import ResolveResult, claim_next_command, enqueue_command, new_command, submit_command_result
from app.workflow import machine
from app.workflow.reaper import reap_once
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="function")
def pg_db():
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url.startswith(("postgresql://", "postgresql+")):
        pytest.fail("TEST_DATABASE_URL must point to PostgreSQL for postgres-marked tests")
    if engine.dialect.name != "postgresql":
        pytest.fail(f"test engine is {engine.dialect.name}, not postgresql")
    init_db()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _migration_head() -> str:
    backend = Path(__file__).resolve().parents[2]
    return ScriptDirectory(str(backend / "alembic")).get_current_head()


def _owner(db):
    owner = User(email="owner@example.com", role=UserRole.OWNER, hashed_password="x")
    db.add(owner)
    db.commit()
    db.refresh(owner)
    return owner


def test_postgres_migration_head_and_jsonb_columns(pg_db):
    version = pg_db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == _migration_head()
    rows = pg_db.execute(
        text(
            """
            SELECT table_name, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND (table_name, column_name) IN (
                ('projects', 'brief'),
                ('projects', 'folder_paths'),
                ('agent_outputs', 'output_json'),
                ('controller_commands', 'payload'),
                ('renders', 'approved_artifact_refs')
              )
            """
        )
    ).all()
    assert len(rows) == 5
    assert {row.data_type for row in rows} == {"jsonb"}

    owner = _owner(pg_db)
    project = machine.create_project(
        pg_db,
        name="JSONB",
        slug="jsonb",
        project_type="youtube_essay",
        owner_id=owner.id,
        brief={"platform": "youtube", "nested": {"language": "en"}},
    )
    found = pg_db.execute(
        text("SELECT id FROM projects WHERE brief @> CAST(:brief AS jsonb)"),
        {"brief": '{"nested": {"language": "en"}}'},
    ).scalar_one()
    assert found == project.id


def test_postgres_enum_labels_match_the_models(pg_db):
    # alembic check does not compare enum labels. If the models persist member
    # names while the migrations create the values, every insert fails with
    # InvalidTextRepresentation instead of a readable schema diff.
    from sqlalchemy import Enum as SAEnum

    from app.db.base import Base

    model = {
        column.type.name: list(column.type.enums)
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, SAEnum) and column.type.name
    }
    migrated = {}
    for type_name, label in pg_db.execute(
        text(
            "SELECT t.typname, e.enumlabel FROM pg_type t "
            "JOIN pg_enum e ON e.enumtypid = t.oid "
            "ORDER BY t.typname, e.enumsortorder"
        )
    ).all():
        migrated.setdefault(type_name, []).append(label)
    assert set(migrated) == set(model)
    for type_name, labels in migrated.items():
        assert model[type_name] == labels, (
            f"enum type {type_name}: migrations create {labels} "
            f"but the models persist {model[type_name]}"
        )


def test_postgres_unique_idempotency_and_rollback(pg_db):
    owner = _owner(pg_db)
    project = machine.create_project(
        pg_db, name="Unique", slug="unique", project_type="youtube_essay", owner_id=owner.id
    )
    task = pg_db.query(Task).filter(Task.project_id == project.id).first()
    duplicate = Task(
        id=str(uuid.uuid4()),
        project_id=project.id,
        stage=1,
        stage_name="PROJECT_INTAKE",
        agent_id="A01",
        status=TaskStatus.PENDING,
        idempotency_key=task.idempotency_key,
        input_version="duplicate",
    )
    pg_db.add(duplicate)
    with pytest.raises(IntegrityError):
        pg_db.commit()
    pg_db.rollback()

    rollback_project = Project(
        id=str(uuid.uuid4()), name="Rollback", slug="rollback", type="youtube_essay"
    )
    pg_db.add(rollback_project)
    pg_db.flush()
    pg_db.rollback()
    assert pg_db.query(Project).filter(Project.slug == "rollback").first() is None


def test_postgres_concurrent_task_claiming(pg_db):
    owner = _owner(pg_db)
    project = machine.create_project(
        pg_db, name="Concurrent", slug="concurrent", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(pg_db, project.id)
    task = pg_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    barrier = threading.Barrier(2)
    results: list[str | None] = []
    errors: list[BaseException] = []

    def claim(worker_id: str) -> None:
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            claimed = machine.start_task(session, task.id, worker_id=worker_id)
            results.append(claimed.id if claimed else None)
        except BaseException as exc:  # noqa: BLE001
            session.rollback()
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=claim, args=(f"worker-{i}",)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not errors
    assert results.count(task.id) == 1
    assert results.count(None) == 1


def test_postgres_concurrent_approvals_are_idempotent(pg_db):
    owner = _owner(pg_db)
    project = machine.create_project(
        pg_db, name="Approval Race", slug="approval-race", project_type="youtube_essay", owner_id=owner.id
    )
    # Replace intake task with editing-plan + gate tasks and a valid output.
    pg_db.query(Task).filter(Task.project_id == project.id).delete()
    editing = Task(
        id="approval-editing",
        project_id=project.id,
        stage=int(WorkflowStage.EDITING_PLAN),
        stage_name=WorkflowStage.EDITING_PLAN.name,
        agent_id="A03",
        status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:editing:v1",
        input_version="v1",
    )
    gate = Task(
        id="approval-gate",
        project_id=project.id,
        stage=int(WorkflowStage.EDITING_PLAN_APPROVAL),
        stage_name=WorkflowStage.EDITING_PLAN_APPROVAL.name,
        agent_id=None,
        status=TaskStatus.WAITING_APPROVAL,
        idempotency_key=f"{project.id}:gate:v1",
        input_version="v1",
    )
    pg_db.add_all([editing, gate])
    pg_db.flush()
    output = AgentOutput(
        project_id=project.id,
        task_id=editing.id,
        agent_id="A03",
        config_version="0.1.0",
        input_version="v1",
        artifact_version="v1",
        output_json={"agent_id": "A03", "summary": "plan", "shots": [{"shot_id": "1"}]},
        validation_status="VALID",
    )
    pg_db.add(output)
    pg_db.flush()
    editing.output_id = output.id
    pg_db.commit()

    # commit() expired these objects. Read the ids here, in the owning thread:
    # touching an expired attribute inside a worker thread would lazy-load it
    # through this session from two threads at once.
    project_id, output_id, owner_id = project.id, output.id, owner.id
    barrier = threading.Barrier(2)
    approval_ids: list[int] = []
    errors: list[BaseException] = []

    def approve() -> None:
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            approval = machine.record_approval(
                session,
                project_id=project_id,
                approval_type="editing_plan",
                artifact_ref=f"agent_outputs:{output_id}",
                artifact_version="v1",
                decision=ApprovalDecision.APPROVE,
                decided_by=owner_id,
            )
            approval_ids.append(approval.id)
        except BaseException as exc:  # noqa: BLE001
            session.rollback()
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=approve) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not errors
    assert len(set(approval_ids)) == 1
    pg_db.expire_all()
    assert pg_db.query(Approval).filter(Approval.project_id == project.id).count() == 1
    assert pg_db.get(Task, gate.id).status == TaskStatus.APPROVED


def test_postgres_worker_recovery_and_reconnection(pg_db):
    owner = _owner(pg_db)
    project = machine.create_project(
        pg_db, name="Recovery", slug="recovery", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(pg_db, project.id)
    task = pg_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    claimed = machine.start_task(pg_db, task.id, worker_id="crashed")
    claimed.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    pg_db.commit()
    assert reap_once(pg_db) == 1
    pg_db.expire_all()
    assert pg_db.get(Task, task.id).status == TaskStatus.QUEUED

    # Dispose pooled connections and verify a fresh session reconnects.
    engine.dispose()
    session = SessionLocal()
    try:
        assert session.execute(text("SELECT 1")).scalar_one() == 1
        assert session.get(Project, project.id) is not None
    finally:
        session.close()


def test_postgres_append_only_events_and_exact_command_result(pg_db):
    owner = _owner(pg_db)
    project = machine.create_project(
        pg_db, name="Events", slug="events", project_type="youtube_essay", owner_id=owner.id
    )
    first_event = pg_db.query(Event).filter(Event.project_id == project.id).order_by(Event.id).first()
    original = (first_event.event_type, first_event.to_state, first_event.reason)

    command_id = enqueue_command(
        pg_db,
        new_command("ping", idempotency_key="postgres-ping"),
        project_id=project.id,
    )
    claimed = claim_next_command(pg_db, controller_id="postgres-controller")
    assert claimed["command_id"] == command_id
    with pytest.raises(PermissionError):
        submit_command_result(
            pg_db,
            ResolveResult(command_id=command_id, ok=True, value={"pong": True}),
            claim_token="wrong-token",
            controller_id="postgres-controller",
        )
    pg_db.rollback()
    result = submit_command_result(
        pg_db,
        ResolveResult(command_id=command_id, ok=True, value={"pong": True}),
        claim_token=claimed["claim_token"],
        controller_id="postgres-controller",
    )
    assert result["duplicate"] is False
    duplicate = submit_command_result(
        pg_db,
        ResolveResult(command_id=command_id, ok=True, value={"pong": True}),
        claim_token=claimed["claim_token"],
        controller_id="postgres-controller",
    )
    assert duplicate["duplicate"] is True
    pg_db.expire_all()
    unchanged = pg_db.get(Event, first_event.id)
    assert (unchanged.event_type, unchanged.to_state, unchanged.reason) == original
    assert pg_db.get(ControllerCommand, command_id).result["value"] == {"pong": True}


def _database_url_for(dbname: str) -> str:
    raw = os.environ["TEST_DATABASE_URL"]
    # SQLAlchemy driver suffix is not understood by pg_dump/pg_restore.
    raw = raw.replace("postgresql+psycopg://", "postgresql://", 1)
    parsed = urlparse(raw)
    return urlunparse(parsed._replace(path=f"/{dbname}"))


def test_postgres_backup_and_restore(pg_db, tmp_path):
    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.fail("pg_dump and pg_restore are required for PostgreSQL backup verification")
    owner = _owner(pg_db)
    project = machine.create_project(
        pg_db,
        name="Backup",
        slug="backup",
        project_type="youtube_essay",
        owner_id=owner.id,
        brief={"restore_check": True},
    )
    source_url = _database_url_for(urlparse(os.environ["TEST_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")).path.lstrip("/"))
    restore_db = f"davance_restore_{uuid.uuid4().hex[:12]}"
    admin_url = _database_url_for("postgres")
    restore_url = _database_url_for(restore_db)
    dump_path = tmp_path / "davance.dump"

    def run(command: list[str]) -> None:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=120)
        assert completed.returncode == 0, completed.stderr

    # Create restore database through the maintenance database.
    from sqlalchemy import create_engine

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{restore_db}"'))
        run(["pg_dump", "--format=custom", "--file", str(dump_path), source_url])
        run(["pg_restore", "--dbname", restore_url, "--no-owner", str(dump_path)])
        restore_engine = create_engine(restore_url)
        try:
            with restore_engine.connect() as connection:
                version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                assert version == _migration_head()
                restored_id = connection.execute(
                    text("SELECT id FROM projects WHERE brief @> CAST(:brief AS jsonb)"),
                    {"brief": '{"restore_check": true}'},
                ).scalar_one()
                assert restored_id == project.id
        finally:
            restore_engine.dispose()
    finally:
        with admin_engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :dbname AND pid <> pg_backend_pid()"
                ),
                {"dbname": restore_db},
            )
            connection.execute(text(f'DROP DATABASE IF EXISTS "{restore_db}"'))
        admin_engine.dispose()


def test_postgres_backup_command_restores_into_a_new_database_only(pg_db, tmp_path):
    """The owner's backup/restore commands: counts read from the dump's own snapshot, restore never overwrites."""
    from app.ops.backups import RestoreRefused, create_backup, restore_backup

    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.fail("pg_dump and pg_restore are required for PostgreSQL backup verification")
    owner = _owner(pg_db)
    machine.create_project(pg_db, name="Backup cmd", slug="backup-cmd", project_type="documentary", owner_id=owner.id)
    source_url = _database_url_for(urlparse(os.environ["TEST_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")).path.lstrip("/"))
    folder = create_backup(source_url.replace("postgresql://", "postgresql+psycopg://", 1), tmp_path)
    restore_db = f"davance_restore_{uuid.uuid4().hex[:12]}"
    restore_url = _database_url_for(restore_db).replace("postgresql://", "postgresql+psycopg://", 1)
    from sqlalchemy import create_engine

    admin_engine = create_engine(_database_url_for("postgres"), isolation_level="AUTOCOMMIT")
    try:
        report = restore_backup(folder, restore_url)  # creates the new database
        assert report["ok"], report
        assert report["schema_revision"]["restored"] == _migration_head() and report["tables_checked"] > 10
        with pytest.raises(RestoreRefused):
            restore_backup(folder, restore_url)
    finally:
        with admin_engine.connect() as connection:
            connection.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :dbname AND pid <> pg_backend_pid()"),
                {"dbname": restore_db},
            )
            connection.execute(text(f'DROP DATABASE IF EXISTS "{restore_db}"'))
        admin_engine.dispose()
