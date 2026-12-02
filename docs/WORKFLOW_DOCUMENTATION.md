# WORKFLOW DOCUMENTATION

**Phase 2 — The 21-stage deterministic state machine**

## Overview

The workflow engine in `app/workflow/machine.py` is the ONLY component that
transitions task state. It implements a 21-stage pipeline with:

- A dependency graph (each stage waits for its upstreams).
- 7 owner-approval gates.
- 13 task states.
- Idempotency keys (no duplicate work).
- SUPERSEDED cascade (when an approved artifact changes).
- Retry with exponential backoff; FAILED after max retries; NEEDS_REVIEW
  after 2 failed correction rounds.
- A reaper for zombie workers (heartbeat timeout).
- An append-only audit log.

The LLM NEVER decides workflow state. It can only produce outputs; the
state machine decides what to do with them.

## The 21 stages

```
01 Project Intake          →  A01
02 Media Scan              →  A02
03 Rights Intake           →  A08
04 Footage Analysis        →  A02
05 Editing Plan            →  A03
06 Editing Plan Approval   →  [OWNER GATE]
07 Resolve Timeline        →  A01 (dispatches to Resolve Controller)
08 Color                   →  A04   ┐
09 Fusion                  →  A05   ├ parallel (all depend on 07)
10 Audio                   →  A06   ┘
11 Final Rights Review     →  A08  [OWNER GATE]
12 Pre-render QC           →  A07
13 Render                  →  A01 (dispatches to Resolve Controller)
14 Post-render QC          →  A07
15 Final Render Approval   →  [OWNER GATE]
16 Thumbnail + SEO         →  A09 + A10  (parallel)
17 Social Publishing Package → A11
18 Package Approval        →  [OWNER GATE]
19 Publish Approval        →  [OWNER GATE]
20 Publishing / Manual Delivery → A11
21 Final Delivery          →  A01
```

## Dependency graph

| Stage | Depends on (must be SUCCEEDED or APPROVED) |
|---|---|
| 1  | (none) |
| 2  | 1 |
| 3  | 1 |
| 4  | 2 |
| 5  | 3, 4 |
| 6  | 5 (gate: owner approves 5's output) |
| 7  | 6 (gate satisfied) |
| 8  | 7 |
| 9  | 7 |
| 10 | 7 |
| 11 | 8, 9, 10 (gate: owner approves the rights report) |
| 12 | 11 (gate satisfied) |
| 13 | 12 |
| 14 | 13 |
| 15 | 14 (gate: owner approves the render) |
| 16 | 15 (gate satisfied) |
| 17 | 16 |
| 18 | 17 (gate: owner approves the package) |
| 19 | 18 (gate: owner approves publish) |
| 20 | 19 (gate satisfied) |
| 21 | 20 |

## The advance() function

```python
def advance(db, project_id) -> {"advanced": int, "blocked": list, "waiting": list}
```

1. Read the project's PENDING tasks, ordered by stage.
2. For each PENDING task:
   - Check dependencies: all upstream stages must be SUCCEEDED (or APPROVED
     if the upstream is a gate).
   - Check approval gate: if this stage IS a gate, the owner must have
     APPROVED the exact artifact version.
   - If deps + gate satisfied → transition to QUEUED.
   - If deps satisfied but gate not → transition to WAITING_APPROVAL.
3. Update the project's rollup status from the task states.
4. Commit (atomic).

`advance()` is idempotent: calling it multiple times has the same effect
as calling it once.

## Task lifecycle

```
PENDING ──advance()──► QUEUED ──start_task()──► RUNNING ──complete_task()──► SUCCEEDED
                                                     │
                     ┌───────────────────────────────┤
                     ▼                               ▼
              fail_task() (retry)              fail_task() (exhausted)
                     │                               │
                     ▼                               ▼
                  QUEUED                         FAILED ──2 corrections──► NEEDS_REVIEW
                     │
                     └──► (reaper: RUNNING + stale heartbeat → QUEUED)

Gate stages:
  PENDING ──advance()──► WAITING_APPROVAL ──owner APPROVE──► APPROVED
                                           ──owner REQUEST_CHANGES──► CHANGES_REQUESTED ──► (re-open upstream)
                                           ──owner REJECT──► REJECTED (terminal)
```

## Approval gates

7 gates, each records the exact `artifact_version`:

| Gate | Stage | Approval type | What the owner approves |
|---|---|---|---|
| Editing Plan Approval | 6 | `editing_plan` | A03's editing blueprint |
| Final Rights Review | 11 | `final_rights_review` | A08's rights report |
| Final Render Approval | 15 | `final_render` | The rendered file + A07's post-render QC |
| Package Approval | 18 | `package` | A09's 3 thumbnails + A10's SEO package + A11's platform packages |
| Publish Approval | 19 | `publish` | The act of publishing (separate from package approval) |

**Decisions:** APPROVE / REQUEST_CHANGES / REJECT (with comments).

- APPROVE → gate → APPROVED; downstream tasks created and advanced.
- REQUEST_CHANGES → gate → CHANGES_REQUESTED; upstream agent re-opened
  with new version; downstream tasks SUPERSEDED.
- REJECT → gate → REJECTED (terminal unless owner re-opens).

## SUPERSEDED cascade

When the owner REQUESTS_CHANGES on the editing plan (stage 5 → gate 6):

1. Gate task 6 → CHANGES_REQUESTED.
2. Upstream task 5's `correction_count` increments; a new task 5 is
   created in PENDING with `input_version = "v1.rev1"`.
3. All tasks with `input_version = "v1"` that depend on task 5 (excluding
   the gate task and the upstream task itself) are marked SUPERSEDED.
4. When the new task 5 completes, it creates a new gate task 6 (PENDING)
   with the new version, which will need re-approval.

This ensures the downstream pipeline always reflects the latest approved
version of each artifact. No stale artifacts reach the final render.

## Idempotency

Every task has an `idempotency_key`:
- For single-agent stages: `{project_id}:stage{N}:{input_version}`
- For multi-agent stages: `{project_id}:stage{N}:{input_version}:{agent_id}`
- For gate stages: `{project_id}:stage{N}:{input_version}`

The key is UNIQUE in the DB. Re-creating a task with the same key is a
no-op (the existing task is kept). This means:
- Calling `advance()` twice doesn't duplicate work.
- Completing two upstream stages that both feed the same downstream
  doesn't create duplicate downstream tasks.
- Re-running a correction doesn't create a duplicate (the `.revN` suffix
  changes the key).

## Retry + failure handling

- `fail_task(error_type, message, context)`: increments `retry_count`.
  - If `retry_count < max_retries` (default 3) → task back to QUEUED
    (worker retries with exponential backoff).
  - If `retry_count >= max_retries`:
    - If `correction_count >= 2` → NEEDS_REVIEW (owner must intervene).
    - Else → FAILED.
- `errors` table: append-only; every failure is recorded with context.
- Rights failures follow a SEPARATE path (route to A08 for asset
  replacement/evidence, not to retry).

## Reaper

`app/workflow/reaper.py` runs as a long-lived process (Docker Compose
service `reaper`). Every 30s:
- Find RUNNING tasks with `heartbeat_at` older than 90s (configurable).
- Transition them back to QUEUED so another worker can pick them up.
- Record an audit event (`by='reaper'`).

This handles worker crashes, OOM kills, and restarts without lost state.

## Worker flow

1. Worker polls `GET /workers/claim?agent_id=A02` (service token or
   editor JWT).
2. Backend finds the oldest QUEUED task for A02, transitions it to
   RUNNING (sets `heartbeat_at`), returns the task.
3. Worker calls the agent: `agent.run(input_data)` → `AgentRunResult`.
4. Worker POSTs to `/workers/{task_id}/complete` (or `/fail`).
5. Backend's `complete_task`:
   - Creates an `agent_outputs` row (JSONB, validation status, cost).
   - Transitions the task to SUCCEEDED.
   - Calls `_create_downstream_tasks` to create the next-stage task(s).
6. The next `advance()` call moves the new tasks PENDING → QUEUED.

Workers send heartbeats every 30s via `POST /workers/{task_id}/heartbeat`
to keep the task alive.
