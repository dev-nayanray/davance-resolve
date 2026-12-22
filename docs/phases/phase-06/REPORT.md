# Phase 6: Agents 1–3. Work report

Branch: `phase/06-agents-1-3`, starting from `e6e4a9b` (Phase 5).
Date: 2026-12-22. Status: **acceptance test passed on generated test clips**. The test against your own judgement
(about 100 of your shots labelled good or bad) **has not been done yet**: the Shots page is ready for it. Until
then, the shot-check thresholds are starting values, not tuned to your footage.
Plan: [PLAN.md](PLAN.md).

## What Phase 6 had to deliver

| Plan item | Result |
|---|---|
| 1. Agent 1: production plan | Done. From the brief and the approved research: direction (goal, audience, tone, length, format, which research report), a script outline (hook, one section per research topic, closing) whose factual lines come **only** from approved findings, each naming its finding, kind and source; a storyboard (one panel per section, the shots it needs, the narration); a schedule of all 24 steps, saying which agent does each and where you approve. Made by fixed rules at $0. With no approved research, the script has no factual lines and says so. The Plan page follows the research approved now (step 1 runs as soon as a project is made, before any research can exist) |
| 2. Agent 2: camera and metadata | Done. At the media-scan step each clip gets camera make and model, picture profile (log / HDR / Rec.709 / **unknown**, never guessed), codec, bit depth, chroma, colour primaries, transfer, colour space and range, timecode, recording date and rotation. Each field says where it came from; a missing one says "not in the file" |
| 3. Agent 2: proxies | Done. A small H.264 proxy per video in `08_Proxy_Media`, named by the file's fingerprint, reused when it exists, written to a temporary name first. Originals are only read (fingerprint checked before and after). Switch: `MEDIA_PROXIES_ENABLED` (on) |
| 4. Agent 3: measured quality | Done, with OpenCV (already installed). Several points across each clip (from the proxy when there is one): focus (sharpness), brightness, clipped highlights and crushed shadows, black frames, shake (frame-to-frame jitter, counted only where the motion reading is reliable), motion, and near-duplicates from picture fingerprints of several frames |
| 5. Replace the false best-shot score | Done. Score = 0.5 focus + 0.3 exposure + 0.2 stability, with the reasons in words ("blurred (sharpness 8, below 25)"). Verdict **keep / check / reject**: black and blurred clips are rejected; of two near-duplicates the better one is kept (more pixels wins a close score) and the other is marked "check". The mock AI no longer invents a score from the file name. The editing plan leaves out rejected clips and duplicates and lists why |
| 6. Your labels | Done. Shots page per project: each clip with its middle frame, verdict, reasons, measurements, camera and your Good / Bad label (with a note; Clear takes it back). Every label is kept as history. An agreement card shows how often Agent 3 agreed with you where it decided, and lists each disagreement. Across projects: `GET /shots/agreement`, counted against the target of 100 |
| 7. Data between agents | Done. Agent 2's camera data and proxies, Agent 3's verdicts and Agent 1's plan reach the editing plan |

No new workflow stage. Nothing removed. Viewers see the Shots and Plan pages; editors and the owner can label.

## Acceptance test

The real backend, worker and frontend on PostgreSQL (a copy of the Phase 5 database, upgraded), `LLM_PROVIDER=mock`,
in Chrome. Five generated 1080p test clips: a test chart (good), a smooth pan over colour bars (good), a
nearly black "lens cap" clip, an out-of-focus clip, and a 720p re-encode of the first clip (a near-duplicate).
The research source is a labelled test note (example.org).

| Check | Result | Evidence |
|---|---|---|
| Agent 2 reads the codec of every clip from the file and makes a proxy of each in `08_Proxy_Media` | PASS | [run log](logs/live6_setup.log) |
| Agent 3: the test chart and the pan are kept; the lens-cap clip (black) and the soft clip (sharpness 8, below 25) are rejected; the copy is a near-duplicate to check | PASS | [run log](logs/live6_setup.log), [screenshot](screenshots/p6-02-shots.png) |
| The editing plan uses only the two kept clips and lists why it left out the other three | PASS | [run log](logs/live6_setup.log) |
| Step 1 ran when the project was made, before the research; the Plan page still uses the research approved afterwards (report v1) | PASS | [run log](logs/live6_setup.log) |
| Plan page: direction, script, storyboard, schedule; the script's fact comes from the approved research and is said once; the legend is marked as a legend | PASS | [screenshot](screenshots/p6-01-plan.png) |
| Shots page: five clips, summary 2 keep · 1 to check · 2 rejected, every middle frame loads, the copy names the clip it repeats | PASS | [screenshot](screenshots/p6-02-shots.png) |
| Owner labels four clips (one against Agent 3, with a note): agreement 3 of 4 (75 %), the disagreement listed with the note; filters work; Clear takes a label out of the count | PASS | [screenshot](screenshots/p6-03-labelled.png) |
| Editor can label and the label counts; viewer sees labels but no buttons; the API refuses a viewer's label (403) and a clip not in the analysis (404); the cross-project count works | PASS | [browser log](logs/live6_browser.log) |
| Phone (390 px): Shots and Plan pages fit | PASS | [shots](screenshots/p6-04-phone-shots.png), [plan](screenshots/p6-05-phone-plan.png) |
| No console errors and no failed requests in the browser | PASS | [browser log](logs/live6_browser.log) |
| The project waits for you at Editing plan approval (not approved) | PASS | [run log](logs/live6_setup.log) |
| Migration 0010 on PostgreSQL: up from empty, model matches (`alembic check`), down, up again; the Phase 5 database copy upgraded with all 54 projects kept | PASS | [log](logs/pg_migration.log) |
| Full suite on PostgreSQL (CI style): 9 PostgreSQL tests, then 569 passed, 1 skipped (the SQLite backup test, which hands over to the PostgreSQL ones) | PASS | [log](logs/pg_suite.log) |
| Full suite on SQLite (570 passed); ruff | PASS | [log](logs/sqlite_final.log), [ruff](logs/ruff.log) |
| Frontend lint, type-check, production build | PASS | [log](logs/frontend_checks.log) |

New tests: `test_phase6.py` (21), including one per test clip (good, smooth pan, black, blurred, dark, bright,
shaky), dark-but-sharp footage is not called soft, the score is reproducible, the better of two duplicates is
kept, camera and technical fields come from the file, proxies are made once and originals are untouched, the
plan is built only from approved research, research approved after step 1 reaches the Plan page, and labels
through the API by role.

All approvals in the test (the research report) were made with the test owner account, in the throwaway
database only. Your projects were not touched.

## Found and fixed during this phase

- **The best-shot score was made up:** the real agent left it empty and the mock AI gave 0.7 to any file whose
  name contained "clip_a". It now comes from measurements.
- **The editing plan could open on a black or blurred clip.** It ordered clips by length only. It now leaves
  them out and says why.
- A clip an older duplicate check had already marked was dropped from the editing plan without a word. It is
  now listed with "duplicate of …".
- The production plan would never have used research: step 1 runs the moment a project is made. The Plan page
  now rebuilds the plan (same rules, $0) with the research approved now; what step 1 stored is kept as the record.
- With only one fact, the script said it twice (hook and topic). Now once.
- While calibrating on test clips: dark footage read as soft (sharpness is now measured after stretching the
  contrast), a 720p copy could beat its original (a close score now goes to the larger picture), and a still
  shot read as shaky from its proxy (shake now counts only where the motion reading is reliable).
- The permission check caught Agent 3 listing proxy files, which only Agent 2 may write. Agent 3 now uses the
  proxies without claiming them.
- First live runs failed on my own test script (a wrong field name, a codec named "h264 High"); fixed in the
  script and the whole run repeated.
- The full suite showed errors once when I ran a second test run at the same time on the same SQLite test file.
  Run alone, it passes; not a product fault ([that run](logs/sqlite_first.log), [run alone](logs/sqlite_second.log)).

## What changed

- Backend: `app/media/vision.py` (new: measurements and verdict), `app/media/camera.py` (technical fields),
  `app/agents/a02_real.py` (camera, proxies, quality), `app/agents/a03_real.py` (leaves out rejected and
  duplicate clips), `app/planning/production.py` (new: the plan), `app/agents/synthetic.py` (Agent 1 makes the
  plan), `app/agents/input_builder.py` (the brief is built in one place), `app/routers/shots.py` and
  `app/routers/plan.py` (new), migration `0010_shot_labels`, `MEDIA_PROXIES_ENABLED`.
- Frontend: `app/projects/[id]/plan` and `app/projects/[id]/shots`, links on the project page.
- Agent catalogue: production planning, camera identification and profile, proxy preparation, blur and focus,
  exposure, camera movement and duplicate detection are VERIFIED (each names its test); script, storyboard and
  best-shot selection stay PARTIAL; creative director NOT STARTED.

## Not verified (honest list)

- **Agreement with your judgement.** Needs about 100 of your own shots labelled on the Shots page. The thresholds
  (for example sharpness below 25 = blurred, below 60 = check) come from test clips and rules of thumb; they will
  likely need tuning on your footage, and I will not tune them without your labels.
- **Real camera files.** Camera, profile and colour fields were tested on FFmpeg-tagged test clips only.
- An AI provider for the plan or the script: none chosen; the plan is made by fixed rules.
- Docker stack with the changes (database not backed up yet); GitHub CI (billing lock).

## Known limitations

- The measurements judge picture quality, not content: a sharp, well-exposed shot of the wrong thing is "keep".
- A deliberately dark, soft or handheld shot will be marked "check" or "reject"; your label is what corrects that.
- Proxies take disk space in `08_Proxy_Media` (switch off with `MEDIA_PROXIES_ENABLED=false`; the analysis then
  reads the originals, more slowly).
- The script outline is an outline: research lines in order, not finished narration.

## Rollback

`alembic downgrade 0009_research_and_ai_spending` drops the `shot_labels` table (labels are lost), then check out
`phase/05-research`. Proxy files in `08_Proxy_Media` can be deleted; nothing depends on them.

## Next phase

Phase 7, Agents 4–6, as in the approved plan.

## Decision needed from you

Label about 100 of your own shots, across a few projects, on each project's Shots page (Good / Bad). Then I can
report how often Agent 3 agrees with you and tune the thresholds from the disagreements.
