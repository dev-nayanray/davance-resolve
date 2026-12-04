# ACTUAL WORKFLOW TRACE

**Date:** 2026-12-04
**Method:** Trace the actual execution path from project creation to worker completion, using the source code + the e2e harness (`scripts/run_e2e_project.py`).

---

## 1. How a project is created and advanced

### Step 1: `POST /projects`
```
routers/projects.py:create_project()
  → machine.create_project(db, name, slug, type, owner_id, brief, ...)
    → creates Project row (status=CREATED)
    → creates Task row (stage=1, agent=A01, status=PENDING, idempotency_key)
    → records Event(project_created)
    → commits
  → machine.advance(db, project.id)
    → finds PENDING task at stage 1, deps=[], no gate
    → transitions PENDING → QUEUED
    → records Event(task_transition)
```

### Step 2: Worker claims + completes stage 1
```
GET /workers/claim?agent_id=A01
  → routers/workers.py:claim_task()
    → finds oldest QUEUED task with agent_id=A01
    → machine.start_task(db, task.id)
      → transitions QUEUED → RUNNING (sets heartbeat_at)
    → returns task info

POST /workers/{task_id}/complete
  → routers/workers.py:complete_task()
    → get_agent("A01") → A01Synthetic
    → _build_agent_input(db, task)
      → reads Project → builds brief dict
      → reads upstream AgentOutputs → finds none (first stage)
    → agent.run(input_data)
      → A01Synthetic.produce_output()
        → calls llm.structured() (Mock or OpenAI)
        → validates against A01Output schema
        → validates with source-of-truth validator
      → returns AgentRunResult(ok=True, output_json=...)
    → machine.complete_task(db, task_id, output_json, agent_id, ...)
      → creates AgentOutput row
      → transitions RUNNING → SUCCEEDED
      → _create_downstream_tasks() → creates stage 2 (MEDIA_SCAN) + stage 3 (RIGHTS_INTAKE) tasks
    → returns CompleteResponse
```

### Step 3: Media intake
```
POST /projects/{id}/media_intake
  → routers/projects.py:media_intake()
    → media_engine.scan_folder(project_root, "02_Raw_Footage")
    → for each file: compute_sha256, create ProjectAsset row
    → commits
```

### Step 4: Worker claims + completes stage 2 (Media Scan / A02)
```
GET /workers/claim?agent_id=A02
  → claims the stage 2 task

POST /workers/{task_id}/complete
  → _build_agent_input(db, task)
    → reads ProjectAsset rows → builds "files" list
  → agent.run(input_data) → A02Real.produce_output()
    → for each file: extract_metadata (FFprobe), compute_phash, detect_scenes
    → LLM best-shot score
    → builds A02Output (media_inventory with SourcedValue fields)
  → machine.complete_task() → creates stage 4 (FOOTAGE_ANALYSIS) task
```

### Step 5: Stage 4 (Footage Analysis) — same pattern
```
POST /workers/{task_id}/complete
  → _build_agent_input: passes "files" from ProjectAsset
  → A02Real.produce_output() (same agent, stage 4)
  → machine.complete_task() → creates stage 5 (EDITING_PLAN) task
```

### Step 6: Stage 5 (Editing Plan / A03)
```
POST /workers/{task_id}/complete
  → _build_agent_input:
    → reads upstream AgentOutputs → finds FOOTAGE_ANALYSIS output
    → sets input_data["media_inventory"] = output_json["media_inventory"]
  → A03Real.produce_output()
    → LLM produces creative blueprint (hook, roles, pacing)
    → validates: filters out shots with unknown sha256s
  → machine.complete_task() → creates stage 6 (EDITING_PLAN_APPROVAL) task (gate, no agent)
```

### Step 7: Stage 6 (Gate) — advance() moves it to WAITING_APPROVAL
```
machine.advance(db, project.id)
  → stage 6 task is PENDING, deps=[stage 5 SUCCEEDED ✓], gate check:
    → _approval_gate_satisfied: looks for APPROVE on the stage 5 output
    → no approval found → returns (False, "awaiting owner approval")
  → transitions PENDING → WAITING_APPROVAL
```

### Step 8: Owner approves
```
POST /approvals
  → machine.record_approval(db, project_id, "editing_plan", artifact_ref, version, APPROVE)
    → creates Approval row
    → finds gate task (stage 6) → transitions WAITING_APPROVAL → APPROVED
    → _create_downstream_tasks() → creates stage 7 (RESOLVE_TIMELINE) task
```

### Steps 9-24: Continue the pattern
- Stage 7 (RESOLVE_TIMELINE): A01 dispatches to Resolve Controller. **On dev, A01 produces a synthetic output (no actual Resolve).**
- Stage 8 (COLOR): A04 runs; `_build_agent_input` passes `media_inventory` (from stage 4) + `brief`.
  **⚠️ GAP:** `_build_agent_input` does NOT pass `editing_plan` to A04. A04's `produce_output` looks for `input_data["media_inventory"]` and `input_data["editing_plan"]`, but the worker only passes `media_inventory` for FOOTAGE_ANALYSIS upstream. **A04 receives `editing_plan` as empty `{}` in the real worker flow.** This means A04's per-shot color analysis works (uses media_inventory) but its LUT selection doesn't use the editing plan context.
- Stage 9 (COLOR_APPROVAL): gate; owner approves.
- Stage 10 (FUSION): A05 runs; `_build_agent_input` passes `media_inventory` + `brief`. A05 needs `editing_plan` for context but does NOT receive it in the real worker flow.
- Stage 11 (AUDIO): A06 runs; `_build_agent_input` passes `media_inventory` + `brief`. A06 needs `rights_report` for the A08 interlock but does NOT receive it in the real worker flow. **The interlock warning fires on empty rights_report.**
- Stage 12 (AUDIO_APPROVAL): gate.
- Stage 13 (FINAL_RIGHTS_REVIEW): A08 runs (self-gate); `_build_agent_input` passes `assets` from ProjectAsset. Agent runs → SUCCEEDED → owner approves → APPROVED.
- Stage 14 (PRE_RENDER_QC): A07 runs; needs `media_inventory`, `editing_plan`, `rights_report` but only receives `media_inventory` + `editing_plan`. `rights_report` is NOT passed.
- Stage 15 (RENDER): On dev, mock renderer (ffmpeg). On production, enqueues to Resolve Controller.
- Stage 16 (POST_RENDER_QC): A07PostRenderReal runs on the rendered file.
- Stage 17 (FINAL_RENDER_APPROVAL): gate.
- Stage 18 (THUMBNAIL): A09 runs; needs `brief`, `editing_plan`, `thumbnails_root`. `_build_agent_input` passes `brief` but NOT `editing_plan` (it only passes editing_plan for stage_name=="editing_plan", and stage 18's upstream is FINAL_RENDER_APPROVAL, not editing_plan). **A09 receives `editing_plan` as empty `{}` in the real worker flow.**
- Stage 19 (SEO): A10 runs; needs `brief`, `editing_plan`. Same issue — `editing_plan` is NOT passed.
- Stage 20 (SOCIAL_PUBLISHING_PACKAGE): A11 runs; needs `seo_package`, `thumbnails`, `render_file_path`, `rights_report`. None of these are passed by `_build_agent_input`. **A11 receives none of its required inputs in the real worker flow.**
- Stages 21-24: gates + manual delivery + final delivery.

---

## 2. The `_build_agent_input` gap (CRITICAL)

The function `_build_agent_input` in `routers/workers.py` only passes:
- `brief` (always, from the project)
- `files` (for A02, from ProjectAsset)
- `assets` (for A08, from ProjectAsset)
- `media_inventory` (from the latest FOOTAGE_ANALYSIS AgentOutput)
- `editing_plan` (from the latest EDITING_PLAN AgentOutput)

It does NOT pass:
- `rights_report` (from A08) → needed by A06 (interlock), A07 (pre-render QC), A11 (AI disclosure)
- `color_plan` (from A04) → not needed by downstream agents (A04 is leaf)
- `render_file_path` → needed by A07 (post-render), A11 (platform packages)
- `thumbnails` (from A09) → needed by A11
- `seo_package` (from A10) → needed by A11
- `editing_plan` to A04, A05, A09, A10 (only passed generically via upstream scan, but the scan only looks for `stage_name == "editing_plan"` — it does find it, but the check is `elif` which means only the FIRST match is used)

**Impact:** In the real worker flow (via HTTP), agents A04–A11 receive incomplete data. The e2e harness (`run_e2e_project.py`) works because it passes data manually, bypassing `_build_agent_input`. The tests pass because they construct input data explicitly.

**This is the #1 disconnect in the system.**

---

## 3. The Dramatiq disconnect (CRITICAL)

`docker-compose.yml` line 78: `command: dramatiq app.agents.synthetic`

This command tells Dramatiq to consume actors from the `app.agents.synthetic` module. However, `app/agents/synthetic.py` has NO `@dramatiq.actor` decorators. Dramatiq will find zero actors and exit immediately (or error).

The actual worker mechanism is HTTP-based REST polling (`GET /workers/claim` → `POST /workers/{id}/complete`). There is no message queue. The Dramatiq dependency and the docker-compose worker command are dead code — they don't connect to anything.

**This means:** in a Docker Compose deployment, the `worker` service will not process any tasks. The backend would need an external worker script (or a cron loop) that calls `GET /workers/claim` repeatedly.
