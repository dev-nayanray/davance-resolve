# Actual Workflow Trace — Task 10

**Date:** 2026-12-04
**Baseline:** `9f05ebd60314b2c633eba92d33a13d67676b2d02`

## Execution paths

There are two worker entry points and one shared execution core:

1. In-process worker: `backend/scripts/worker_loop.py`
2. HTTP worker: `backend/app/routers/workers.py`
3. Shared stage execution: `backend/app/workflow/execution.py`
4. Shared inputs: `backend/app/agents/input_builder.py`

Both paths claim with a per-attempt token, heartbeat during execution,
complete/fail under that token, and advance the workflow afterwards.

## Stage trace

| Stage | Execution |
|---:|---|
| 1 Project Intake | A01 coordinator/brief |
| 2 Media Scan | A02 real media inventory |
| 3 Rights Intake | A08 rights evidence rules |
| 4 Footage Analysis | A02 analysis |
| 5 Editing Plan | A03 blueprint/shots |
| 6 Editing Plan Approval | Owner gate |
| 7 Resolve Timeline | OTIO export; Resolve commands in resolve mode |
| 8 Color | A04 color plan/analysis |
| 9 Color Approval | Owner gate |
| 10 Fusion | A05 Fusion plan |
| 11 Audio | A06 audio analysis/plan, rights-intake input |
| 12 Audio Approval | Owner gate |
| 13 Final Rights Review | A08 plus owner self-gate |
| 14 Pre-render QC | A07 pre-render QC |
| 15 Render | Verified mock or Resolve render lifecycle |
| 16 Post-render QC | A07 post-render QC on verified completed render |
| 17 Final Render Approval | Owner gate |
| 18 Thumbnail | A09 exactly three thumbnails |
| 19 SEO | A10 SEO package |
| 20 Social Publishing Package | A11 platform packages/manual ZIP |
| 21 Package Approval | Owner gate |
| 22 Publish Approval | Separate owner gate |
| 23 Publishing / Manual Delivery | Approved publication records/manual package readiness |
| 24 Final Delivery | Delivery PDF/ZIP generation |

## Approval and artifact rules

- Downstream input selection uses the latest task per stage only.
- Correction, failed, superseded, invalid, wrong-agent, non-current, or
  unapproved gated artifacts are not valid inputs.
- Approval must match approval type, artifact reference, and exact artifact
  version.
- Package approval and publish approval are separate; both must approve the
  exact package artifact before stage 23 inputs are valid.
- Domain-invalid outputs are stored for review but blocked from downstream
  creation.

## Render trace

Production render sequence:

1. Validate stage, approved artifacts, Fusion completion, rights, pre-QC,
   project root, and exports containment.
2. Create versioned render row with idempotency key.
3. Enqueue `render_add_job`; wait for exact acknowledgement and job ID.
4. Persist job ID; enqueue job-specific `render_start`; wait for ack.
5. Poll normalized `render_status`; persist progress.
6. Handle disconnect, timeout, cancellation, failure, and ambiguous ack loss
   without blindly duplicating add/start.
7. Verify output file, FFprobe metadata, dimensions/FPS, and SHA-256.
8. Atomically mark `COMPLETED`; only then may post-render QC run.

Mock mode uses FFmpeg and the same verified-completion metadata rule, but it
is not Resolve workstation evidence.

## Controller command trace

Backend enqueue → `controller_commands` PENDING → atomic claim with token and
lease → controller executes one command → exact result submission → COMPLETED
or FAILED. Duplicate result submission with the same claim token is
idempotent. Unknown commands and wrong tokens are rejected. Events are
append-only audit records, not queue state.
