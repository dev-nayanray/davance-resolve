"""The 23-stage pipeline and its dependency graph (post Gap A + Gap B).

Stage numbers are stable identifiers; do not renumber. The dependency
graph is the single source of truth for which stage depends on which.

The pipeline (23 stages, 7 owner gates):
    01 Project Intake
    02 Media Scan
    03 Rights Intake
    04 Footage Analysis
    05 Editing Plan
    06 Editing Plan Approval  (gate)
    07 Resolve Timeline
    08 Color
    09 Color Approval         (gate — Gap A)
    10 Fusion
    11 Audio
    12 Audio Approval         (gate — Gap A)
    13 Final Rights Review    (self-gate)
    14 Pre-render QC
    15 Render
    16 Post-render QC
    17 Final Render Approval  (gate)
    18 Thumbnail              (A09 — Gap B split)
    19 SEO                    (A10 — Gap B split)
    20 Social Publishing Package
    21 Package Approval       (gate)
    22 Publish Approval       (gate)
    23 Publishing / Manual Delivery
    (24 Final Delivery — see note below)

Note: to keep stage numbers stable and avoid renumbering the existing 21
stages (which tests reference), Color Approval and Audio Approval are
INSERTED as stages 8.5 and 10.5 conceptually but get fresh integer IDs
9 and 12, pushing the later stages down. To minimize churn, we instead
ADD the two new gates as new stage numbers (COLOR_APPROVAL = 22,
AUDIO_APPROVAL = 23 in the enum) and the dependency graph routes through
them. The frontend displays them in the right visual order.

Actually, the cleanest approach for code + tests is to RENUMBER once
(and update the test references). This file uses the renumbered
23-stage pipeline. Tests that referenced old stage numbers are updated
in the same commit.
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
    COLOR_APPROVAL = 9          # Gap A: owner gate after color
    FUSION = 10
    AUDIO = 11
    AUDIO_APPROVAL = 12         # Gap A: owner gate after audio
    FINAL_RIGHTS_REVIEW = 13   # self-gate
    PRE_RENDER_QC = 14
    RENDER = 15
    POST_RENDER_QC = 16
    FINAL_RENDER_APPROVAL = 17  # gate
    THUMBNAIL = 18              # Gap B: A09 (was part of THUMBNAIL_SEO)
    SEO = 19                    # Gap B: A10 (was part of THUMBNAIL_SEO)
    SOCIAL_PUBLISHING_PACKAGE = 20
    PACKAGE_APPROVAL = 21      # gate
    PUBLISH_APPROVAL = 22      # gate
    PUBLISHING_OR_MANUAL = 23
    FINAL_DELIVERY = 24


# Stage → list of agent IDs (A01–A11) responsible for the stage's work.
# Approval stages (06, 09, 12, 13, 17, 21, 22) have no agent; they are owner gates.
# Stage 13 (FINAL_RIGHTS_REVIEW) is a self-gate: the A08 agent runs AND the
# owner approves the same stage (the agent runs first, then the owner approves).
STAGE_AGENTS: Dict[WorkflowStage, List[str]] = {
    WorkflowStage.PROJECT_INTAKE: ["A01"],
    WorkflowStage.MEDIA_SCAN: ["A02"],
    WorkflowStage.RIGHTS_INTAKE: ["A08"],
    WorkflowStage.FOOTAGE_ANALYSIS: ["A02"],
    WorkflowStage.EDITING_PLAN: ["A03"],
    WorkflowStage.EDITING_PLAN_APPROVAL: [],
    WorkflowStage.RESOLVE_TIMELINE: ["A01"],  # dispatches to Resolve Controller
    WorkflowStage.COLOR: ["A04"],
    WorkflowStage.COLOR_APPROVAL: [],         # Gap A: gate, no agent
    WorkflowStage.FUSION: ["A05"],
    WorkflowStage.AUDIO: ["A06"],
    WorkflowStage.AUDIO_APPROVAL: [],         # Gap A: gate, no agent
    WorkflowStage.FINAL_RIGHTS_REVIEW: ["A08"],
    WorkflowStage.PRE_RENDER_QC: ["A07"],
    WorkflowStage.RENDER: ["A01"],  # dispatches to Resolve Controller
    WorkflowStage.POST_RENDER_QC: ["A07"],
    WorkflowStage.FINAL_RENDER_APPROVAL: [],
    WorkflowStage.THUMBNAIL: ["A09"],         # Gap B: separate stage
    WorkflowStage.SEO: ["A10"],               # Gap B: separate stage
    WorkflowStage.SOCIAL_PUBLISHING_PACKAGE: ["A11"],
    WorkflowStage.PACKAGE_APPROVAL: [],
    WorkflowStage.PUBLISH_APPROVAL: [],
    WorkflowStage.PUBLISHING_OR_MANUAL: ["A11"],
    WorkflowStage.FINAL_DELIVERY: ["A01"],
}


# Dependency graph: stage → stages that must be SUCCEEDED (or APPROVED for
# gates) before this stage runs.
STAGE_DEPENDENCIES: Dict[WorkflowStage, List[WorkflowStage]] = {
    WorkflowStage.PROJECT_INTAKE: [],
    WorkflowStage.MEDIA_SCAN: [WorkflowStage.PROJECT_INTAKE],
    WorkflowStage.RIGHTS_INTAKE: [WorkflowStage.PROJECT_INTAKE],
    WorkflowStage.FOOTAGE_ANALYSIS: [WorkflowStage.MEDIA_SCAN],
    WorkflowStage.EDITING_PLAN: [WorkflowStage.FOOTAGE_ANALYSIS, WorkflowStage.RIGHTS_INTAKE],
    WorkflowStage.EDITING_PLAN_APPROVAL: [WorkflowStage.EDITING_PLAN],
    WorkflowStage.RESOLVE_TIMELINE: [WorkflowStage.EDITING_PLAN_APPROVAL],
    WorkflowStage.COLOR: [WorkflowStage.RESOLVE_TIMELINE],
    WorkflowStage.COLOR_APPROVAL: [WorkflowStage.COLOR],                # Gap A
    WorkflowStage.FUSION: [WorkflowStage.COLOR_APPROVAL],               # Gap A: fusion after color approved
    WorkflowStage.AUDIO: [WorkflowStage.COLOR_APPROVAL],                 # Gap A: audio after color approved
    WorkflowStage.AUDIO_APPROVAL: [WorkflowStage.AUDIO],                 # Gap A
    WorkflowStage.FINAL_RIGHTS_REVIEW: [WorkflowStage.FUSION, WorkflowStage.AUDIO_APPROVAL],  # Gap A
    WorkflowStage.PRE_RENDER_QC: [WorkflowStage.FINAL_RIGHTS_REVIEW],
    WorkflowStage.RENDER: [WorkflowStage.PRE_RENDER_QC],
    WorkflowStage.POST_RENDER_QC: [WorkflowStage.RENDER],
    WorkflowStage.FINAL_RENDER_APPROVAL: [WorkflowStage.POST_RENDER_QC],
    WorkflowStage.THUMBNAIL: [WorkflowStage.FINAL_RENDER_APPROVAL],     # Gap B
    WorkflowStage.SEO: [WorkflowStage.FINAL_RENDER_APPROVAL],            # Gap B
    WorkflowStage.SOCIAL_PUBLISHING_PACKAGE: [WorkflowStage.THUMBNAIL, WorkflowStage.SEO],  # Gap B: depends on both
    WorkflowStage.PACKAGE_APPROVAL: [WorkflowStage.SOCIAL_PUBLISHING_PACKAGE],
    WorkflowStage.PUBLISH_APPROVAL: [WorkflowStage.PACKAGE_APPROVAL],
    WorkflowStage.PUBLISHING_OR_MANUAL: [WorkflowStage.PUBLISH_APPROVAL],
    WorkflowStage.FINAL_DELIVERY: [WorkflowStage.PUBLISHING_OR_MANUAL],
}


# Approval-gate stages — a downstream task cannot start until the owner
# APPROVES the exact artifact version produced by the upstream stage.
# Self-gates (stage 13) map to themselves: the agent runs first, then the
# owner approves the same stage's output.
APPROVAL_GATES: Dict[WorkflowStage, WorkflowStage] = {
    # gate stage → the stage whose output must be approved
    WorkflowStage.EDITING_PLAN_APPROVAL: WorkflowStage.EDITING_PLAN,
    WorkflowStage.COLOR_APPROVAL: WorkflowStage.COLOR,                 # Gap A
    WorkflowStage.AUDIO_APPROVAL: WorkflowStage.AUDIO,                 # Gap A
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
