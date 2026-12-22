"""The catalogue must match the owner's documents and must not overstate what works."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.agents.catalog import (
    COMPONENT_BY_STAGE,
    COMPONENTS,
    LEGACY_AGENTS,
    MAIN_AGENTS,
    SHARED_COMPONENTS,
    SUB_AGENTS,
    agent_status,
)
from app.workflow.qc_status import WorkStatus
from app.workflow.stages import STAGE_AGENTS
from app.workflow.states import TaskStatus


def test_catalogue_has_the_documented_size():
    assert (len(MAIN_AGENTS), len(SUB_AGENTS), len(SHARED_COMPONENTS)) == (18, 113, 18)
    assert len(COMPONENTS) == 36, "ids must be unique"


def test_every_working_stage_has_exactly_one_responsible_component():
    working = {stage for stage, agents in STAGE_AGENTS.items() if agents}
    assert set(COMPONENT_BY_STAGE) == working
    assert sum(len(c.stages) for c in COMPONENTS.values()) == len(working)


def test_every_old_agent_id_is_mapped():
    assert set(LEGACY_AGENTS) == {f"A{n:02d}" for n in (*range(1, 12), *range(13, 19))}
    assert {new for ids in LEGACY_AGENTS.values() for new in ids} <= set(COMPONENTS)


@pytest.mark.parametrize("sub", [s for s in SUB_AGENTS.values() if s.status == WorkStatus.VERIFIED], ids=lambda s: s.id)
def test_verified_means_a_test_exists(sub):
    assert sub.evidence, f"{sub.name} is marked VERIFIED without evidence"
    file_name, _, test_name = sub.evidence.partition("::")
    source = (Path(__file__).parent / file_name).read_text(encoding="utf-8")
    assert re.search(rf"^def {re.escape(test_name)}\(", source, re.M), f"{sub.evidence} does not exist"


def test_no_one_but_the_owner_can_be_the_source_of_owner_approved():
    assert all(s.status != WorkStatus.OWNER_APPROVED for s in SUB_AGENTS.values())
    assert all(agent_status(c) != WorkStatus.OWNER_APPROVED for c in COMPONENTS.values())


def test_every_task_state_has_a_work_status():
    from app.workflow.qc_status import task_work_status

    for state in TaskStatus:
        assert task_work_status(5, state) in WorkStatus
    assert task_work_status(5, TaskStatus.SUCCEEDED) == WorkStatus.COMPLETED_NOT_VERIFIED
    assert task_work_status(16, TaskStatus.SUCCEEDED, {"qc_status": "PASS"}) == WorkStatus.VERIFIED
