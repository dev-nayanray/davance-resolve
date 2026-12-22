# Phase 7: Agents 4–6. Work report

Branch: `phase/07-agents-4-6`, starting from `e4144e8` (Phase 6).
Date: 2026-12-23. Status: **acceptance test passed on generated test clips, against the Resolve stand-in**.
The plan's own test, "edit and grade the Sendai sample", **has not been done**: I do not have the Sendai footage.
Real DaVinci Resolve is not verified either (as in Phase 4, it needs the probe run on the Mac mini).
Plan: [PLAN.md](PLAN.md).

## What Phase 7 had to deliver

| Plan item | Result |
|---|---|
| 1. A-roll, B-roll, missing shots | Done. A clip is A-roll when its sound has speech, found by a measured rule (voice-band energy share, a 2–8 Hz syllable rhythm, loudness swings and changing sound shape; all four must pass, and the reason is shown). Other clips are B-roll. Per section of the plan, the edit says which shots are missing and how many seconds are short |
| 2. Main timeline | Done. A-roll on V1 in recording order, B-roll on V1 between talking parts and as cutaways on V2 over the A-roll (at least 2 s each), camera sound on A1. A dissolve where a section changes, only when both clips have media to spare (otherwise a cut, with the reason). Multi-camera: clips from different cameras recorded at the same time (half their length or more) become one group; the edit switches angle every 5 s without repeating a moment. Synced by the files' recording times, not by sound |
| 3. Highlight and short | Done. Highlight: the best-scored kept shots, up to 6 s each, in recording order, about 120 s; when there is not enough footage it says how long it is and why. Short: 3 s shots up to 60 s, 9:16 by centre crop (no smart reframing); under 15 s of footage, no short and a note |
| 4. Versioned timelines in Resolve | Done against the stand-in. Every run writes `<project>_main_vN`, `_highlight_vN`, `_short_vN` (OTIO, V1/V2/A1 with dissolves) and imports each; the short gets its own 1080x1920 size. A timeline already in Resolve is never replaced: version 1 stays next to version 2 |
| 5. Your changes | Done. Edit & Grade page: per clip, role (A-roll, B-roll, leave out), the section it belongs to, and the part to use (from / to), with a note. Every change is kept as history; a later change adds to the one before; Take back ends it. Changes are applied each time the edit is made, so they survive a rerun. The rerun is the owner's "Make the edit again" (the existing owner-only restart) |
| 6. Agent 5: technical correction | Done. Three frames per clip; white balance by grey world (limited to ±25 %, eased back if it would clip highlights), exposure to a target brightness (limited, highlight-protected), the log conversion LUT the camera metadata names. Clips are grouped by camera and matched to the camera that carries the A-roll. **Each correction is checked**: applied to the frames as Resolve applies a CDL and measured again; a correction that cannot reach the target, or a cast it could only partly remove, fails its check and says so |
| 7. Agent 6: look and nodes | Done. Four looks (natural, warm documentary, cool, high contrast) as CDLs, chosen on the Edit & Grade page; an optional creative LUT from the LUT folder. Node plan: 1 correction, 2 look, 3 creative LUT. Resolve's scripting cannot add nodes: if a clip has fewer nodes, node 1 is applied and the rest becomes a manual step with the exact values, never merged into node 1 |
| 8. Highlight and short renders | Done (mock renderer). The render step also renders the highlight (`highlight_16x9`) and the short (`shorts_9x16`, cropped to fill), runs post-render QC on each, and shows both on the final render approval with the main edit. QC, delivery and publishing still use the main render. Nothing is approved or published for you |
| 9. Compare versions | Done. Any two edit versions: clips added, removed, trimmed and moved (section or track), role changes with the reason, section lengths and totals; grade changes when there are two grades |

## Acceptance test

The real backend, worker and frontend on PostgreSQL (a copy of the Phase 6 scratch database, upgraded),
`LLM_PROVIDER=mock`, `RENDER_MODE=mock`, in Chrome. Five generated 1080p clips with camera and recording-time
tags: the guide talking (Windows text-to-speech reading a test sentence) on camera A and the same moment from
camera B two seconds later, a street pan, a harbour picture and a blue-tinted dusk clip on camera C.
Target length 45 s.

| Check | Result | Evidence |
|---|---|---|
| The two talking clips are A-roll (speech found), the other three B-roll | PASS | [setup log](logs/live7-setup.log) |
| The two angles form a multi-camera group; the edit switches between them; cutaways on V2 | PASS | [setup log](logs/live7-setup.log), [screenshot](screenshots/p7-03-compare.png) |
| Highlight made, with a note that the footage is short of 2 minutes; short is 9:16, 60 s | PASS | [setup log](logs/live7-setup.log) |
| Timeline v1 written as main, highlight and short | PASS | [setup log](logs/live7-setup.log) |
| Edit & Grade page: version, timelines, multi-camera sync note, missing shots, highlight, short, correction check per clip | PASS | [screenshot](screenshots/p7-01-edit-v1.png) |
| Owner leaves out the harbour clip (with a note) and keeps 2–9 s of the street clip; chooses the warm look | PASS | [screenshot](screenshots/p7-02-changes.png) |
| Editor sees the change form but not "Make the edit again"; viewer sees the changes and no controls; the API refuses a viewer's change (403) | PASS | [browser log](logs/live7-browser.log) |
| Owner makes the edit again: version 2; the left-out clip stays out; every use of the street clip is inside 2–9 s | PASS | [browser log](logs/live7-browser.log), [finish log](logs/live7-finish.log) |
| Compare v1 and v2: the harbour clip removed, trims and moves listed, lengths of both | PASS | [screenshot](screenshots/p7-03-compare.png) |
| Timeline v2 made; the v1 files are still there (nothing overwritten) | PASS | [finish log](logs/live7-finish.log) |
| Colour step used the chosen warm look; the blue clip's cast corrected and its check passed; cameras matched to an A-roll camera | PASS | [finish log](logs/live7-finish.log), [screenshot](screenshots/p7-05-grade.png) |
| Render step: main, highlight (16:9) and short (1080x1920) rendered and checked; the project waits at the final render approval (not approved) | PASS | [finish log](logs/live7-finish.log) |
| Phone (390 px): the Edit & Grade page fits | PASS | [screenshot](screenshots/p7-04-phone-edit.png) |
| No console errors or failed requests in the browser | PASS | browser logs |
| Migration 0011 on PostgreSQL: up, down, up; the Phase 6 database copy upgraded with its 57 projects and 12 labels kept | PASS | [cycle](logs/migration_cycle.log), [upgrade](logs/migration_upgrade_p6_copy.log) |
| Full suite on SQLite: 587 passed; ruff clean | PASS | [log](logs/pytest_sqlite_full.log), [ruff](logs/ruff.log) |
| Full suite on PostgreSQL (CI style): 9 PostgreSQL tests passed; the rest 586 passed, 1 failed (a test picked the highlight render instead of the main one, see below); after the fix that file passed (23) | PASS after a test fix | [PostgreSQL tests](logs/pytest_postgres.log), [full run](logs/pytest_postgres_full_first.log), [rerun](logs/pytest_postgres_rerun_core_defects.log) |
| Frontend lint, type-check, production build | PASS | [build](logs/frontend_build.log) |

The highlight and the short passed QC **with warnings**: freeze frames, because three of the test patterns are
still pictures. That is the footage, not the cut.

All approvals in the test (editing plan twice, colour, audio, final rights) were test approvals with the test
owner account, in the throwaway database only. The final render was not approved. Your projects were not touched.

New tests: `test_phase7.py` (17): the speech rule (speech-like sound vs tone, noise, no sound), roles, cutaways
and your tag, multi-camera switching, missing shots and a short highlight, a 2-minute highlight, dissolves and
the OTIO tracks, a change surviving the rerun through the API with roles, compare counts, versioned timelines
in the stand-in, highlight and short renders with QC, blue-cast correction checked on frames, a correction that
cannot reach its target failing, the CDL formula, camera matching and the node plan, look nodes applied or turned
into a manual step, the chosen look reaching the colour step, and white balance never clipping highlights.

## Tests changed (intent kept)

- `test_core_defects.py`: the multi-clip render test checks that every clip is in the edit, not that the edit has
  exactly three shots (an edit may now use a clip twice, as a cutaway). The helper takes a target length.
- `test_owner_control.py`: the test projects get a 4 s target for their 5 s of footage, so AUTO mode has nothing
  missing to show the owner, as the tests intend; the AUTO "asks the owner" test uses a mute clip.
- `test_llm.py`: the AI's editing suggestion is stored next to the rules' edit and marked not applied.
- `test_resolve_conform.py`, `test_production_integration.py`: timeline and file names carry the version
  (`_timeline_v1`, `_main_v1`); the integration test finds the main render among main, highlight and short.
- `test_core_defects.py` (again): the multi-clip test asks for the main render, not any render of the project.
- `test_dashboard_api.py`: the final render approval shows the highlight and the short after the main video.
- `test_api_routes.py`: the five new routes are in the smoke list.

## Found and fixed during this phase

- **The Resolve render looked for the timeline under the wrong key** and always used the fallback name. Fixed.
- First draft of the multi-camera cut stayed on the better-scored angle; it now switches angle.
- The first correction raised red and blue by 25 % on a mostly-green test picture and clipped 13 % of it (the
  check caught it). White balance now eases back rather than clip, and clipping counts channel values, so a
  saturated colour is not called clipped.
- On PostgreSQL one test took "the first render" of the project, which can now be the highlight (12 s instead of
  15 s); SQLite happened to return the main one. The test now asks for the main render, as the product code
  already does (QC, delivery, publishing and previews were changed to leave the highlight and short out).
- Draft edits gave 1-second cutaways and starved the closing; both fixed before the acceptance run.
- The AI's editing suggestion (mock in tests) was presented as if used: it is now stored as a suggestion, not applied.

## What changed

- Backend: `app/media/speech.py`, `app/editing/` (edit, changes, compare), `app/grading/grade.py` (new);
  `a02_real.py` (speech), `a03_real.py` (the edit), `a04_real.py` (correction, look, nodes);
  `app/media/otio_export.py` (multi-track OTIO with dissolves); `app/workflow/execution.py` (versioned
  timelines; highlight and short renders with QC); `app/render/` (cut per render, centre crop, `highlight_16x9`
  preset); `app/resolve/conform.py` (look nodes); `app/routers/edit.py` (new); migration `0011_edit_changes`.
- Resolve controller: `open_timeline` command; `import_otio` sets a timeline's own size and counts clips on every
  track; `apply_grade` applies nodes 2 and 3 where the clip has them. The stand-in learned several tracks,
  transitions, timeline settings and node counts (assumptions about real Resolve, marked in the code).
- Frontend: `app/projects/[id]/edit` (Edit & Grade), link on the project page.
- Agent catalogue: Agent 4 timeline, A-roll, multi-camera, highlight and shorts; Agent 5 exposure, white
  balance, camera matching and colour QC; Agent 6 grading and node graph are VERIFIED (each names its test).
  B-roll choice, transitions, colour space, LUTs, look development and shot matching stay PARTIAL.

## Not verified (honest list)

- **The Sendai sample** (the plan's test). Please send it or say where it is.
- **Real DaVinci Resolve**: multi-track OTIO import, dissolves, `SetSetting` for the short's size, `SetCurrentTimeline`,
  and CDL/LUT on nodes 2–3 were tested against the stand-in only.
- **Your own recordings**: the speech rule was tuned on generated sound and one text-to-speech voice; wind, music
  under speech or a quiet speaker may be misjudged. Your role tag overrides it.
- Grade quality by eye: the checks are numbers on three frames per clip, not a colourist's judgement.
- Content: B-roll is chosen by score and rotation, not by what it shows; no smart reframing for the short;
  multi-camera sync by camera clocks, not by sound.
- Docker stack with the changes (database not backed up yet); GitHub CI (billing lock).

## Rollback

`alembic downgrade 0010_shot_labels` drops `edit_changes` (your edit changes are lost), then check out
`phase/06-agents-1-3`. Versioned OTIO files and renders can be deleted; nothing else depends on them.

## Next phase

Phase 8, Agents 7–9. Voice needs your decision (see the checklist).

## Decisions needed from you

1. The Sendai sample footage, to run the plan's own test.
2. The Resolve probe on the Mac mini (from Phase 4), so the timeline and node steps can be checked in real Resolve.
