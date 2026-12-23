# Phase 11: full integration. Work report

Branch `phase/11-integration`, starting from `b1bc3e1` (Phase 10 follow-up). Date: 2026-12-23. Plan: [PLAN.md](PLAN.md).

Status: **the acceptance test passed.** A documentary and a photo project each went from brief to approved delivery
with nothing skipped:
- in all four modes (AUTO, MANUAL, HYBRID, CUSTOM);
- one at a time and both at once;
- through power cuts, no network, a full disk and Resolve closing.

The tests run in pytest. They also ran for real: backend, worker and reaper as separate processes on PostgreSQL, with
the worker killed in the middle of a render.

Every approval in these runs is a **test approval in a throwaway database**. Nothing was published, and no paid
service was used.

Four real faults were found and fixed (details below):
1. **A power cut in the middle of a render blocked that project for good.** Found on the live run.
2. **A Resolve export cut off in the middle could never be retried.**
3. **A full disk gave a confusing error, and the step retried by itself into the same full disk.**
4. **The colour check printed "99999900 % off grey"** for a picture of one colour.

Not done, and why:

- **The real Sendai sample.** It is not here yet (decision 10). A stand-in documentary made of generated clips with
  sound was used instead. The real sample is NOT VERIFIED.
- **Real provider bills.** No paid AI provider is chosen (decision 6). The cost check uses a priced stand-in provider
  that keeps its own invoice. Real bills are NOT VERIFIED.
- **Real Resolve.** The free Resolve on this PC refuses outside scripts (Phase 10). "Resolve closes" was tested against
  the strict stand-in. NOT VERIFIED against real Resolve.
- **Docker and GitHub CI**: NOT VERIFIED, for the same reasons as before (decisions 1 and 3).

## What Phase 11 had to deliver

| Plan item | Result |
|---|---|
| Full Sendai Nature Documentary | Done with the stand-in documentary (3 generated clips with sound: an interview, a forest morning, a river), all 24 steps, from brief to the approved delivery package. The real sample: NOT VERIFIED. |
| Full photo project | Done. Four generated photos (landscape, warm light, portrait, dark), all 12 photo steps, to the delivery ZIP after the final approval. |
| Both at once | Done. Both projects in one studio, two workers taking turns. No file of one project refers to the other's folder. |
| Failure: power | Done, in the tests and live (below). A step whose worker dies is given back by the reaper and finishes once, with one result. |
| Failure: network | Done. Both projects finish with every connection outside this computer refused, and nothing even tried to connect. |
| Failure: disk | Done. A "disk full" in the middle of the photo export stops only that step, with a plain message. Nothing is delivered. Try again finishes it once space is back. |
| Failure: Resolve | Done against the stand-in. Resolve closing in the middle of the export stops the step with the reason, and nothing is delivered. After Resolve is back, Try again exports into a new folder; the cut-off folder stays as it was. |
| Cost totals against provider bills | Done with a priced stand-in provider. Its invoice, the spending ledger, the Cost page (total, per project, number of calls), the dashboard total and the month's spending agree to the cent. |

## Acceptance test

**What "nothing skipped" means here.** These are the checks in `test_phase11_integration.py`, applied to every run:

- the project is COMPLETED, and its steps are exactly its own pipeline (24 video or 12 photo);
- every step succeeded or was approved;
- every agent step has a valid result without error;
- every approval gate has a decision;
- the owner-only gates (final rights, final render, package, publishing, final photo approval) were decided by the
  owner in every mode, never automatically;
- the originals are unchanged;
- the delivery is there (video: the report and the package ZIP with its manifest; photo: the ZIP with its manifest).

**How each mode is checked:**

| Mode | What must be true |
|---|---|
| AUTO | Steps start by themselves. A creative approval is automatic unless the result has warnings; then it waits for you. |
| MANUAL | You start every agent step, and you decide every approval. |
| HYBRID | Steps start by themselves; you decide every approval. |
| CUSTOM | Per-agent modes. Documentary: the editing plan MANUAL, colour AUTO. Photos: colour MANUAL, design AUTO. Exactly those steps waited for you. |

### The tests (pytest)

`backend/app/tests/test_phase11_integration.py`, 10 tests:
- the documentary in each of the four modes;
- the photo project in each of the four modes;
- both projects at once;
- the one-colour picture message.

`backend/app/tests/test_phase11_failures.py`, 7 tests:
- a power cut during the render and during the photo export;
- no network;
- a full disk;
- Resolve closing;
- cost totals;
- the ffmpeg thread limit.

All pass. Full suite:

| Database | Result | Log |
|---|---|---|
| SQLite | **739 passed, 1 skipped, 0 failed** (11 min 50 s) | [logs/full_sqlite.log](logs/full_sqlite.log) |
| PostgreSQL 16 | **748 passed, 1 skipped, 0 failed** (13 min 24 s; the 9 extra are the PostgreSQL-only tests) | [logs/full_pg.log](logs/full_pg.log) |

The one skip is the face-model test, which runs only when `PHOTO_FACE_MODEL` is set (it was not set for this run;
the face model itself was verified in Phase 10). Ruff: all checks passed.

### The live run (real processes, a real power cut)

The script is `live11.py`, in the scratch folder. It runs on PostgreSQL (`p11_live`, a copy of the Phase 10 scratch
database), with the backend on port 8010. Your Docker stack holds port 8000 and was not touched.

The backend, the reaper and a worker run as separate processes. The owner is played by
`backend/scripts/run_integration.py`, over HTTP, as you would do in the dashboard. That script refuses to run without
`--i-understand-this-approves-everything` and needs an empty folder.

When the render (step 15) or the photo export (step 109) is running, the script kills the worker's whole process tree
with no warning, as when the power goes, then starts a new worker. To make the test quick, the heartbeat timeout was
set to 15 s.

1. **Run 2** ([logs/live_run2.log](logs/live_run2.log)): **found a real fault.**
   - The photos finished.
   - The documentary stopped at the render with "render already exists for idempotency key with status VERIFYING".
   - The reaper had given the step back, but the cut-off render was still marked as running. The retry found it under
     the same key and refused, and would have refused forever.
   - The pytest test had passed because it cut the power before any render existed. The test now starts from a render
     that is in the middle of being checked. On the old code it fails ([logs/render_cut_on_old_reaper.log](logs/render_cut_on_old_reaper.log));
     with the fix it passes ([logs/render_cut_fixed.log](logs/render_cut_fixed.log)).
2. **Run 3** ([logs/live_run3.log](logs/live_run3.log)): the owner script itself died before it began. numpy could
   not get memory ("OpenBLAS error: Memory allocation still failed"). See "Memory on this PC" below.
3. **Run 4**, with the fix ([logs/live_run4.log](logs/live_run4.log),
   [logs/run4_cut_events.txt](logs/run4_cut_events.txt)):
   - **13:50:45** The worker claimed the render.
   - **13:51:01** The reaper gave the step back ("heartbeat older than 15s; recovery 1/3"), and in the same moment
     closed the cut-off render v01 as "interrupted: the worker stopped (power cut or crash) during this render".
   - **13:51:07** A new worker took the step and started a new version, v02. ffmpeg then could not get memory, so the
     step stopped for review, with the reason. It did not retry by itself.
   - The owner pressed Try again ([logs/live_run4_resume.log](logs/live_run4_resume.log)). The first two tries failed
     the same way. On the third, with `FFMPEG_THREADS=2` ([logs/live_run4_resume2.log](logs/live_run4_resume2.log)),
     v05 rendered.
   - The final render, package and publishing approvals followed.
   - **Both projects COMPLETED: 24 of 24 video steps and 12 of 12 photo steps.** One result for each cut step.
   - The interrupted and failed versions (v01 to v04) were kept as they were, never overwritten and never delivered.

   The cut of the photo export came too late: the export finished in the same second as the cut (SUCCEEDED 13:50:41).
   On real processes, only the render cut tested recovery. The photo export cut is covered by the pytest test, with a
   half-written file left behind.

### Memory on this PC

During this phase, the PC often had less than 1 GB of free memory, because of the other programs running on it. This
caused several failures:
- ffmpeg failed with "Cannot allocate memory" or "Error encoding a frame";
- numpy failed;
- once, Windows answered "the paging file is too small".

The app handled each one the same way: the step stopped with the reason, nothing was delivered, and Try again worked
once memory was available. The live runs and the test runs used `OPENBLAS_NUM_THREADS=1` and `FFMPEG_THREADS=2`.
Phase 12 measures the right settings with a benchmark before advising anything.

## Faults found and fixed

| Fault | Fix | Proof |
|---|---|---|
| A power cut during a render blocked the project for good (the retry was refused because of the cut-off render). | The reaper closes the reclaimed task's unfinished renders as "interrupted" (event `render_interrupted`). The retry makes a new version and never overwrites the old file. `backend/app/workflow/reaper.py` | Live run 4; the test fails on the old code. |
| A Resolve export cut off in the middle could never be retried ("refusing to export into a folder that has files"). | The new attempt exports into a fresh folder (`<version>_try2`, ...). The cut-off folder stays as it was. `backend/app/photo/runner.py` | [logs/resolve_retry_on_old_code.log](logs/resolve_retry_on_old_code.log); the test passes with the fix. |
| A full disk showed a raw Python error, and the step retried by itself into the same full disk. | New `backend/app/ops/disk.py`: "the disk is full (file). Free some space (or check the disk), then press Try again. Nothing was delivered from this attempt." Type `disk_full`, not retried automatically. | `test_disk_full_in_the_middle_of_the_photo_export` |
| A picture of one colour gave "99999900 % off grey". | "far off grey: one colour fills the picture (almost no green to compare with)". `backend/app/grading/grade.py` | `test_a_one_colour_picture_gets_a_readable_colour_message` |
| Several things failed when the PC was short of memory. | Optional `FFMPEG_THREADS` setting (0, the default, leaves ffmpeg unchanged). | `test_ffmpeg_threads_setting_limits_the_render_and_ffmpeg_accepts_it`; live run 4 |

Also: the test database fixture now removes a leftover `test_davance.db` from a killed run, so the next run does not
fail with a duplicate user.

## Changed files

- `backend/app/workflow/reaper.py`: closes interrupted renders.
- `backend/app/photo/runner.py`: fresh folder for a Resolve retry.
- `backend/app/ops/disk.py` (new), `backend/app/agents/base.py`, `backend/app/workflow/execution.py`: disk-full
  handling.
- `backend/app/grading/grade.py`: the colour message.
- `backend/app/config.py`, `backend/app/render/mock_renderer.py`, `.env.example`: `FFMPEG_THREADS`.
- `backend/app/tests/test_phase11_integration.py` and `test_phase11_failures.py` (new), `conftest.py`.
- `backend/scripts/run_integration.py` (new): the owner driver for a running stack.
- `docs/phases/phase-11/`, `docs/phases/CHECKLIST.md`.

## What you need to do

Nothing new. The open decisions are unchanged:
- the Sendai sample (decision 10);
- the AI provider (decision 6);
- the Resolve probe on the Mac mini (decision 4);
- Docker's database backup (decision 1).
