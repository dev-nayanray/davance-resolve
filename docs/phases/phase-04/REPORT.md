# Phase 4: DaVinci Resolve integration. Work report

Branch: `phase/04-davinci-resolve`, starting from `a2e252b` (Phase 3).
Date: 2026-12-21. Status: **acceptance test passed against the stand-in**. **Nothing has run on a real
DaVinci Resolve yet**, so the integration itself stays NOT VERIFIED until the probe passes on your Mac mini
(steps at the end).
Plan: [PLAN.md](PLAN.md).

## The most important finding

The Resolve controller and probe from earlier phases called methods that **do not exist** in Resolve's published
scripting API (for example `OpenProject`, `AddClipsToMediaPool`, `ImportOTIO`, `AddRenderJob(settings)`; full list
in [PLAN.md](PLAN.md)). Their tests passed only because the fake Resolve in the tests copied the same invented
methods. On a real Resolve, no command would have worked. Both are now rewritten against the published API, and
the new stand-in refuses anything Resolve does not have.

## What Phase 4 had to deliver

| Plan item | Result |
|---|---|
| 1. Published API | Done. Controller (24 commands, no delete or publish) and probe rewritten. A strict stand-in, `resolve_controller/fake_resolve.py`, offers only published methods with their documented argument shapes and renders real files with ffmpeg |
| 2. Your installed version | Done. Resolve 20 or later. The controller runs only on the exact version the probe passed on; after an update it stops and says "run the probe again". Resolve 19 fails the probe |
| 3. Capability matrix | Done. The probe has 14 required checks and 4 optional features (CDL, LUT, Text+ title, audio placement), each tried twice to prove a repeat adds nothing. It writes `RESOLVE_ACCEPTANCE_REPORT.json` and `RESOLVE_CAPABILITY_MATRIX.md`. The controller reports the result in a heartbeat, and the project's Resolve page shows it |
| 4. Shared paths | Done. `PATH_MAP` translates every path in a command and in results, and writes a translated copy of the OTIO file; a path outside the map is refused |
| 5. Colour, titles, markers, audio | Done. Before each render the approved plans are applied in Resolve (the "conform"): CDL per clip, the camera's conversion LUT when the file is in the LUT folder, a Text+ title, the cleaned audio on its own track, the audio notes as markers. What cannot be done automatically stops the render with a list of hand steps |
| 6. Render, verify, recover | Done. Render settings use documented keys only. The file is checked against the plan's length (within 3 frames or 1 %). If Resolve quits during a render, the render goes to review and nothing is queued again |
| 7. Manual steps | Done: [docs/RESOLVE_MANUAL_STEPS.md](../../RESOLVE_MANUAL_STEPS.md) |

## Acceptance test

All runs used the real backend, worker, controller and frontend processes on PostgreSQL, with
`RENDER_MODE=resolve` and the stand-in in place of Resolve.

| Check | Result | Evidence |
|---|---|---|
| Probe on the stand-in: 14 of 14 required checks and 4 of 4 features PASS; verified report written | PASS | [probe log](logs/probe-standin.log), [matrix](RESOLVE_CAPABILITY_MATRIX.standin.md), [report](RESOLVE_ACCEPTANCE_REPORT.standin.json) |
| Probe on a stand-in pretending to be Resolve 19: FAIL, no verified report | PASS | `test_probe_fails_closed_on_resolve_19` |
| Timeline stage: project created with 30 fps and 1920×1080, media imported, OTIO timeline built, project saved | PASS | [run log](logs/e2e-run.log) |
| First render: grade, title, audio and markers applied, then stopped with 2 hand steps (a lower third and an end card); nothing rendered; one event recorded | PASS | [run log](logs/e2e-run.log), [screenshot](screenshots/p4-02-render-waits-for-hand-work.png) |
| Try again with the same list: rendered `v02`, 1920×1080, 30 fps, 19.0 s, H.264 + AAC, then waits at Final render approval (not approved by me) | PASS | [run log](logs/e2e-run.log), [screenshot](screenshots/p4-04-conform-run-waits-for-approval.png) |
| S-Log3 clip got the Sony-SLog3 LUT; the two Rec.709 clips got no LUT | PASS | [conform results](logs/e2e-conform-results.log) |
| `.drp` backup before every critical command (13 of 14; the first command opens the project, so there is nothing to back up yet) | PASS | [conform results](logs/e2e-conform-results.log) |
| Resolve quits during the render: NEEDS_REVIEW, "nothing was re-queued", no file left, one render job only | PASS | [crash log](logs/e2e-crash.log), [controller log](logs/live-controller-crash2.log), [screenshot](screenshots/p4-03-resolve-quit-mid-render.png) |
| Resolve quits after the job is queued but before it starts: FAILED (nothing was rendering), a later Try again starts fresh | PASS | [log](logs/e2e-crash-before-start.log), [controller log](logs/live-controller-crash.log) |
| A project with hand steps that nobody does stays stopped | PASS | [log](logs/e2e-manual.log) |
| Resolve updated after the probe: the controller refuses work and the Resolve page names both versions and says to run the probe again | PASS | [browser log](logs/browser-version-changed.log), [screenshot](screenshots/p4-06-version-changed.png), [controller log](logs/live-controller-newversion.log) |
| Resolve page: says plainly it is the stand-in and that this says nothing about a real Resolve; it never counts as verified | PASS | [screenshot](screenshots/p4-01-resolve-standin.png), [browser log](logs/browser-standin.log) |
| Viewer can read the Resolve page; phone (390 px): no sideways scrolling, results stay readable | PASS | [screenshot](screenshots/p4-05-resolve-phone.png), browser log |
| Controller unit tests against the stand-in (paths, versions, identity checks, backups, every command, repeats, cancel, crash, probe) | PASS: 24 of 24 | `backend/app/tests/test_resolve_controller.py` |
| Conform and manual-step flow | PASS: 7 of 7 | `backend/app/tests/test_resolve_conform.py` |
| Full suite, SQLite | PASS: 514 passed | [log](logs/pytest_sqlite.log) |
| Full suite on PostgreSQL, run the way CI runs it | PASS: migration cycle and `alembic check` clean; PostgreSQL tests 9 of 9; the rest 513 passed, 1 skipped. (My first try of the 9 failed 2 because I set PATH wrongly for `pg_dump`; the log says so, and the rerun is on a fresh database) | [log](logs/pytest_postgres.log) |
| Migration 0008 (controller heartbeats): upgrade, `alembic check`, downgrade to base, upgrade, downgrade to 0007, upgrade | PASS, no drift | [log](logs/migrations.log) |
| The live test database (a copy of Phase 3's) upgraded from 0007 to 0008 | PASS | [log](logs/live-db-upgrade.log) |
| Frontend lint, type-check, production build; ruff | PASS | [log](logs/frontend_checks.log) |

Browser test: 12 of 12 checks, plus 2 of 2 for the version change. The browser console showed only the
expected `/auth/refresh` 401 on the sign-in page.

The final render's QC shows one warning: "freeze frames 3". The test footage is FFmpeg test patterns, which
stand still; this is the QC working, not a render problem.

## Found and fixed during this phase

- **Invented Resolve API** (see above). Nothing could have worked on Resolve.
- **The OTIO export labelled the A1 audio track as video.** Resolve (and the stand-in) would have read six
  picture tracks' worth of cuts. A1 is now an audio track pointing at the same source files.
- **The timeline stage crashed in Resolve mode** (`timeline_name` passed twice). It had never run with
  `RENDER_MODE=resolve`. Fixed, with a test that fails if the bug comes back.
- **Render settings used keys Resolve does not document** (`OutputPath`, `Filename`, …). Now only documented keys.
- **The render file's length was never compared with the plan.** A render shorter than the approved edit is now refused.
- **The timeline stage logged a failed `open_project` for every new project** (open, then create). It is now one
  command that opens or creates.
- **Stand-in cancel race:** a cancelled render could still leave a full file. Fixed in the stand-in (it matters
  for the test's honesty, not for Resolve).
- Found by the browser test: hand steps ran together on one line; the message said "Retry" but the button
  says "Try again"; the Resolve page was 443 px wide on a phone; the version-change warning was hidden behind the
  stand-in warning; on a phone the word PASS broke over two lines. All fixed and checked again.

## What changed

- `resolve_controller/`: `controller/adapter.py` (rewritten), `controller/paths.py` (new), `controller/main.py`
  (heartbeat with status, keeps running when Resolve is not), `probe/verify_api.py` (rewritten), `probe/matrix.py`
  (new), `fake_resolve.py` and `standin/` (new), `README.md`, `.env.example` (`PATH_MAP`).
- Backend: `resolve/conform.py` (new), `render/dispatcher.py` (conform, manual steps, length check, crash review),
  `render/presets.py`, `workflow/execution.py`, `media/otio_export.py`, `resolve/client.py` (allow-list matches the
  controller), `routers/misc.py` (`POST /controller/heartbeat`, controllers on the Resolve status), model and
  migration `0008_controller_heartbeats`.
- Frontend: Resolve page rewritten; hand steps shown one per line on the project, task and QC pages.
- Docs: [RESOLVE_INTEGRATION.md](../../RESOLVE_INTEGRATION.md) rewritten, [RESOLVE_MANUAL_STEPS.md](../../RESOLVE_MANUAL_STEPS.md) new.
- Tests: 16 tests of the invented API removed; 31 new tests.

## Not verified (honest list)

- **DaVinci Resolve itself.** Every Resolve call is from the published scripting README and is accepted by the
  strict stand-in, but none has run on Resolve. Points to watch on the first real run are listed in
  [RESOLVE_INTEGRATION.md](../../RESOLVE_INTEGRATION.md#things-to-check-on-the-real-resolve-not-verified).
- **What grades and titles look like.** The stand-in stores the CDL, LUT and title but does not draw them into the
  rendered pixels, so the rendered colours here prove nothing about colour.
- **Docker Compose**: not started (your Docker database still has no backup).
- **GitHub CI**: billing lock; the PostgreSQL run above repeats CI's steps locally.
- **A real AI provider**: all runs used the mock provider.

## Known limitations

- Lower thirds and end cards are always hand steps; only the Text+ title is inserted.
- CDL and LUT both go on node 1. In Resolve a node's LUT is applied after its grade; check log clips on the first real run.
- A render job that was queued but never started can stay in Resolve's render queue; the controller never deletes jobs.
- "Try again" with the same hand-step list counts as "done". The system cannot see whether you actually did them.
- Carried from Phase 3: the colour step ignores the comment on "Request changes".

## Rollback

Stop the services, back up the database (`python -m scripts.backup`), `alembic downgrade 0007_manual_work_lock`,
deploy the Phase 3 code (`a2e252b`). Only the heartbeat table is lost. The downgrade itself is in the migration log
above. Running the Phase 3 code on the downgraded database was not repeated in this phase; the only schema change
is the one new table.

## Backup status

All tests ran on separate scratch databases; your Docker database was not touched. `main` is untouched.

## What to run on the Mac mini

1. Install the controller and set the Resolve scripting variables
   ([resolve_controller/README.md](../../../resolve_controller/README.md), sections 1–2).
2. Open Resolve Studio, then: `python -m probe.verify_api --test-clip /path/to/a/5-second/clip.mov`
3. Send me `davance_probe/RESOLVE_ACCEPTANCE_REPORT.json` and `RESOLVE_CAPABILITY_MATRIX.md` (they contain no
   machine name). If anything fails, its detail says which call and what Resolve answered.

## Next phase

Phase 5 (research agent) needs your choice of AI provider and monthly budget; it is paid, so I will not choose it.
Decisions still needed are in [../CHECKLIST.md](../CHECKLIST.md).
