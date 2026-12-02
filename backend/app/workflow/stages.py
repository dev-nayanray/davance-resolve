"""The 21-stage pipeline and its dependency graph.

Stage numbers are stable identifiers; do not renumber. The dependency
graph is the single source of truth for which stage depends on which.

The pipeline:
    01 Project Intake
    02 Media Scan
    03 Rights Intake
    04 Footage Analysis
    05 Editing Plan
    06 Editing Plan Approval  (gate)
    07 Resolve Timeline
    08 Color
    09 Fusion
    10 Audio
    11 Final Rights Review    (gate)
    12 Pre-render QC
    13 Render
    14 Post-render QC
    15 Final Render Approval  (gate)
    16 Thumbnail + SEO         (parallel: A09 + A10)
    17 Social Publishing Package
    18 Package Approval       (gate)
    19 Publish Approval       (gate)
    20 Publishing / Manual Delivery
    21 Final Delivery
"""
from __future__ import annotations

from enum import IntEnum
from typing import Dict, List


class WorkflowStage(IntEnum):
    PROJECT_INTAKE = 1
    MEDIA_SCAN = 2
    RIGHTS_INTAKE = 3
    FOOTAGE_ANALYSIS = 4
    EDITING_PLAN = 5
    EDITING_PLAN_APPROVAL = 6
    RESOLVE_TIMELINE = 7
    COLOR = 8
    FUSION = 9
    AUDIO = 10
    FINAL_RIGHTS_REVIEW = 11
    PRE_RENDER_QC = 12
    RENDER = 13
    POST_RENDER_QC = 14
    FINAL_RENDER_APPROVAL = 15
    THUMBNAIL_SEO = 16
    SOCIAL_PUBLISHING_PACKAGE = 17
    PACKAGE_APPROVAL = 18
    PUBLISH_APPROVAL = 19
    PUBLISHING_OR_MANUAL = 20
    FINAL_DELIVERY = 21


# Stage → list of agent IDs (A01–A11) responsible for the stage's work.
# Approval stages (06, 11, 15, 18, 19) have no agent; they are owner gates.
STAGE_AGENTS: Dict[WorkflowStage, List[str]] = {
    WorkflowStage.PROJECT_INTAKE: ["A01"],
    WorkflowStage.MEDIA_SCAN: ["A02"],
    WorkflowStage.RIGHTS_INTAKE: ["A08"],
    WorkflowStage.FOOTAGE_ANALYSIS: ["A02"],
    WorkflowStage.EDITING_PLAN: ["A03"],
    WorkflowStage.EDITING_PLAN_APPROVAL: [],
    WorkflowStage.RESOLVE_TIMELINE: ["A01"],  # dispatches to Resolve Controller
    WorkflowStage.COLOR: ["A04"],
    WorkflowStage.FUSION: ["A05"],
    WorkflowStage.AUDIO: ["A06"],
    WorkflowStage.FINAL_RIGHTS_REVIEW: ["A08"],
    WorkflowStage.PRE_RENDER_QC: ["A07"],
    WorkflowStage.RENDER: ["A01"],  # dispatches to Resolve Controller
    WorkflowStage.POST_RENDER_QC: ["A07"],
    WorkflowStage.FINAL_RENDER_APPROVAL: [],
    WorkflowStage.THUMBNAIL_SEO: ["A09", "A10"],  # parallel
    WorkflowStage.SOCIAL_PUBLISHING_PACKAGE: ["A11"],
    WorkflowStage.PACKAGE_APPROVAL: [],
    WorkflowStage.PUBLISH_APPROVAL: [],
    WorkflowStage.PUBLISHING_OR_MANUAL: ["A11"],
    WorkflowStage.FINAL_DELIVERY: ["A01"],
}


# Dependency graph: stage → stages that must be SUCCEEDED before this stage runs.
STAGE_DEPENDENCIES: Dict[WorkflowStage, List[WorkflowStage]] = {
    WorkflowStage.PROJECT_INTAKE: [],
    WorkflowStage.MEDIA_SCAN: [WorkflowStage.PROJECT_INTAKE],
    WorkflowStage.RIGHTS_INTAKE: [WorkflowStage.PROJECT_INTAKE],
    WorkflowStage.FOOTAGE_ANALYSIS: [WorkflowStage.MEDIA_SCAN],
    WorkflowStage.EDITING_PLAN: [WorkflowStage.FOOTAGE_ANALYSIS, WorkflowStage.RIGHTS_INTAKE],
    WorkflowStage.EDITING_PLAN_APPROVAL: [WorkflowStage.EDITING_PLAN],
    WorkflowStage.RESOLVE_TIMELINE: [WorkflowStage.EDITING_PLAN_APPROVAL],
    WorkflowStage.COLOR: [WorkflowStage.RESOLVE_TIMELINE],
    WorkflowStage.FUSION: [WorkflowStage.RESOLVE_TIMELINE],
    WorkflowStage.AUDIO: [WorkflowStage.RESOLVE_TIMELINE],
    WorkflowStage.FINAL_RIGHTS_REVIEW: [WorkflowStage.COLOR, WorkflowStage.FUSION, WorkflowStage.AUDIO],
    WorkflowStage.PRE_RENDER_QC: [WorkflowStage.FINAL_RIGHTS_REVIEW],
    WorkflowStage.RENDER: [WorkflowStage.PRE_RENDER_QC],
    WorkflowStage.POST_RENDER_QC: [WorkflowStage.RENDER],
    WorkflowStage.FINAL_RENDER_APPROVAL: [WorkflowStage.POST_RENDER_QC],
    WorkflowStage.THUMBNAIL_SEO: [WorkflowStage.FINAL_RENDER_APPROVAL],
    WorkflowStage.SOCIAL_PUBLISHING_PACKAGE: [WorkflowStage.THUMBNAIL_SEO],
    WorkflowStage.PACKAGE_APPROVAL: [WorkflowStage.SOCIAL_PUBLISHING_PACKAGE],
    WorkflowStage.PUBLISH_APPROVAL: [WorkflowStage.PACKAGE_APPROVAL],
    WorkflowStage.PUBLISHING_OR_MANUAL: [WorkflowStage.PUBLISH_APPROVAL],
    WorkflowStage.FINAL_DELIVERY: [WorkflowStage.PUBLISHING_OR_MANUAL],
}


# Approval-gate stages — a downstream task cannot start until the owner
# APPROVES the exact artifact version produced by the upstream stage.
APPROVAL_GATES: Dict[WorkflowStage, WorkflowStage] = {
    # gate stage → the stage whose output must be approved
    WorkflowStage.EDITING_PLAN_APPROVAL: WorkflowStage.EDITING_PLAN,
    WorkflowStage.FINAL_RIGHTS_REVIEW: WorkflowStage.FINAL_RIGHTS_REVIEW,  # self-gate
    WorkflowStage.FINAL_RENDER_APPROVAL: WorkflowStage.POST_RENDER_QC,
    WorkflowStage.PACKAGE_APPROVAL: WorkflowStage.SOCIAL_PUBLISHING_PACKAGE,
    WorkflowStage.PUBLISH_APPROVAL: WorkflowStage.PACKAGE_APPROVAL,
}


def stage_dependencies(stage: WorkflowStage) -> List[WorkflowStage]:
    """Return the list of stages that must be SUCCEEDED before `stage` runs."""
    return STAGE_DEPENDENCIES.get(stage, [])


def stage_agents(stage: WorkflowStage) -> List[str]:
    """Return the agent IDs responsible for `stage`'s work."""
    return STAGE_AGENTS.get(stage, [])
