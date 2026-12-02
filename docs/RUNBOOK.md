# RUNBOOK — Production Readiness Checklist + On-Station Failure Drills

**Phase 7 — Final Testing and Production Readiness**

This document is the owner's checklist for declaring the system Production Ready.
It covers:
1. The production-readiness checklist (what must be verified).
2. The 11 failure drills (7 verified on the dev sandbox; 4 to run on-station).
3. The on-station drill runbook (step-by-step for the 4 on-station drills).

## Production-readiness checklist

Before declaring Production Ready, the owner must verify:

| # | Item | Where | Status |
|---|---|---|---|
| 1 | 102 pytest tests pass on the dev sandbox | `pytest app/tests/ -q` | ✅ DONE |
| 2 | End-to-end smoke test: a full project runs from intake to manual delivery | `python -m scripts.run_e2e_project` | ✅ DONE |
| 3 | 7 failure drills pass on the dev sandbox (missing media, reaper, render fail, BLOCKED asset, zero-frame QC fail, owner rejection, restart + recovery, backup + restore, audit log, idempotent advance) | `test_phase7.py` | ✅ DONE |
| 4 | The Resolve Controller probe runs on-station and produces `RESOLVE_API_VERIFIED.json` | editing workstation | ⏳ PENDING (owner) |
| 5 | The Resolve Controller connects to Resolve and executes a test project | editing workstation | ⏳ PENDING (owner) |
| 6 | Gate A: a real project with real raw footage produces an approved editing plan + a correct Resolve timeline | editing workstation | ⏳ PENDING (owner) |
| 7 | Gate B: a real project renders, passes post-render QC, receives owner approval, produces a delivery report | editing workstation | ⏳ PENDING (owner) |
| 8 | Gate C: 3 real projects complete; the 4 on-station failure drills recover without lost state | editing workstation | ⏳ PENDING (owner) |
| 9 | Nightly `pg_dump` backup + 30-day retention + tested restore | production server | ⏳ PENDING (owner) |
| 10 | Platform credentials configured (or manual delivery confirmed as the delivery path) | production server | ⏳ PENDING (owner) |
| 11 | LLM provider configured (or mock provider confirmed for dev) | production server | ⏳ PENDING (owner) |
| 12 | Image-generation API configured (or mock provider confirmed for dev) | production server | ⏳ PENDING (owner) |

The system is NOT Production Ready until all 12 items are verified.

## The 11 failure drills

### Drills verified on the dev sandbox (7 drills — ✅ DONE)

| # | Drill | What it tests | Test |
|---|---|---|---|
| 1 | Missing/corrupt media | A02 records a corrupt file; doesn't crash the pipeline | `test_drill_01_missing_file_handled_gracefully` |
| 2 | Agent heartbeat stale → reaper | A RUNNING task with a stale heartbeat is re-queued by the reaper | `test_drill_02_reaper_requeues_zombie` |
| 3 | Render failure → re-render | A corrupt render → QC FAIL; re-render succeeds (version increments) | `test_drill_03_render_failure_then_success` |
| 4 | BLOCKED asset → QC FAIL | A BLOCKED asset causes pre-render QC to FAIL; replacing → PASS | `test_drill_04_blocked_asset_fails_qc` |
| 5 | Zero-frame render (HEVC bug) | A zero-frame render → render_complete FAIL → QC FAIL | `test_drill_05_zero_frame_render_fails_qc` |
| 6 | Owner rejection | Owner REQUESTS_CHANGES → upstream re-runs with a new version | `test_drill_06_owner_rejection` |
| 7 | Restart + recovery | Close the session (restart), reopen, advance() resumes | `test_drill_07_restart_recovery` |
| 8 | Backup + restore | Dump the DB (copy for SQLite), restore, all state intact | `test_drill_08_backup_and_restore` |
| 9 | Audit log | Every task transition writes an Event row | `test_drill_09_audit_log` |
| 10 | Idempotent advance() | Calling advance() multiple times doesn't duplicate work | `test_drill_10_idempotent_advance` |
| 11 | E2E smoke test | A full project runs from intake to manual delivery | `test_drill_11_e2e_smoke_test` |

### Drills to run on-station (4 drills — ⏳ PENDING)

These drills require the editing workstation with DaVinci Resolve running.
They cannot be reproduced on the dev sandbox (no Resolve, no NAS, no real LLM).

| # | Drill | What it tests | How to run |
|---|---|---|---|
| A | Resolve disconnect | The controller loses connection to Resolve mid-command; the task FAILS; retry resumes | See runbook below |
| B | Resolve closed during render | Resolve is closed mid-render; the controller detects incomplete output; the task FAILS; re-render | See runbook below |
| C | NAS/storage failure | The project's NAS share goes offline; the workflow pauses with a clear error; restore → resume | See runbook below |
| D | API key revoked (LLM) | The LLM provider's API key is revoked; agent returns provider error; retry 3x; NEEDS_REVIEW; rotate key; resume | See runbook below |

## On-station drill runbook

### Drill A: Resolve disconnect

**Goal:** verify the controller handles a mid-command Resolve disconnect.

**Steps:**
1. Start the backend + the Resolve Controller (per `docs/RESOLVE_INTEGRATION.md`).
2. Create a project + run it to stage 7 (Resolve Timeline).
3. The controller picks up the `import_otio` command.
4. While the controller is executing the command, close DaVinci Resolve
   (File → Quit, or kill the process).
5. The controller's adapter returns `ok=False, error='Resolve is not running'`.
6. The backend records the failure as a `controller_result` event with `ok=False`.
7. The workflow engine retries the task (up to 3 times with exponential backoff).
8. Restart DaVinci Resolve + open a project.
9. The next retry succeeds; the task completes.
10. Verify: the project's task graph shows the task as SUCCEEDED (after retry).

**Pass criteria:** the task eventually succeeds; no project state is lost.

### Drill B: Resolve closed during render

**Goal:** verify the controller detects an incomplete render.

**Steps:**
1. Start the backend + the Resolve Controller.
2. Create a project + run it to stage 13 (Render).
3. The controller picks up the `render_add_job` + `render_start` commands.
4. While the render is in progress, close DaVinci Resolve.
5. The controller's `render_status` check returns `ok=False` (Resolve not running).
6. The backend records the failure.
7. The workflow engine retries the task.
8. Restart Resolve + re-open the project + re-dispatch the render.
9. The re-render succeeds; post-render QC (stage 14) validates the file.
10. Verify: the rendered file passes post-render QC (no zero frames).

**Pass criteria:** the re-render produces a valid file; no zero frames.

### Drill C: NAS/storage failure

**Goal:** verify the workflow pauses gracefully when the project's storage goes offline.

**Steps:**
1. Start the backend + the Resolve Controller.
2. Create a project with `project_root` on a NAS share.
3. Run media intake (the NAS is online).
4. Advance to stage 4 (Footage Analysis).
5. Unmount the NAS share (or make it unreachable).
6. The A02 agent tries to read the file → ffprobe fails → A02 records the
   corrupt file.
7. The pipeline continues but with no usable footage (A03 produces an empty
   blueprint).
8. The owner is notified (the project status moves to NEEDS_REVIEW).
9. Remount the NAS.
10. Re-run media intake + advance the workflow.
11. Verify: the project recovers and continues.

**Pass criteria:** no project data is lost; the workflow pauses + resumes.

### Drill D: API key revoked (LLM)

**Goal:** verify the system handles a revoked LLM API key gracefully.

**Steps:**
1. Configure the LLM provider with a valid API key (Phase 3+).
2. Create a project + advance to a stage that calls the LLM (e.g. stage 5,
   Editing Plan — when the real LLM agent is configured).
3. Revoke the API key (in the provider's dashboard).
4. The next agent call returns a 401/403 from the provider.
5. The agent framework retries 3 times with exponential backoff.
6. After 3 failures, the task moves to NEEDS_REVIEW.
7. The owner rotates the API key (in the `.env` or Docker secret).
8. Restart the backend (or the worker) to pick up the new key.
9. Re-queue the task (transition from NEEDS_REVIEW to QUEUED via the dashboard).
10. The task succeeds on the next run.

**Pass criteria:** the system doesn't crash; the task moves to NEEDS_REVIEW;
the owner rotates the key + the task succeeds on re-run.

## Gate C acceptance criteria

The owner declares Production Ready after:

1. **3 real projects** complete end-to-end on the editing workstation:
   - A 5-minute YouTube essay (16:9).
   - A 60-second Short (9:16).
   - A 30-minute documentary master (ProRes).
2. **All 4 on-station failure drills** recover without lost state.
3. **Backup + restore** is verified: nightly `pg_dump` → restore to a fresh
   Postgres → all 3 projects' state is intact.
4. **Performance**: a single project from intake to delivery within a
   target wall-clock time (e.g. 4 hours including render time, depending on
   footage length).
5. **Cost**: per-project LLM + image-generation cost is reported in the
   dashboard (the `agent_outputs` table records `cost_usd` per run).
6. **Documentation**: all 8 documents are reviewed + up-to-date:
   - README.md
   - ARCHITECTURE.md
   - IMPLEMENTATION_PLAN.md (docs/)
   - API_DOCUMENTATION.md
   - RESOLVE_INTEGRATION.md
   - WORKFLOW_DOCUMENTATION.md
   - TESTING.md
   - CHANGELOG.md
   - RUNBOOK.md (this file)

The owner signs off on Production Readiness after all of the above pass.
