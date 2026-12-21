# Phase 1: Core foundation. Work report

Branch: `phase/01-core-foundation`, starting from `771bcf6` (local tag `pre-phase-1`).
Date: 2026-12-21. Status: **acceptance test passed**, with the exceptions listed under "Not verified".

## What Phase 1 had to deliver

| Plan item | Result |
|---|---|
| Fix the Phase 1 defects found in the audit, each with a test that failed before the fix | Done. 21 defect tests failed 20/21 on the old code ([logs/defects-before.log](logs/defects-before.log)) and pass now |
| Approve / Request changes / Reject, and a licence form, in the dashboard | Done. Screens below |
| Retry and restart for stopped projects | Done (owner only). Restart makes a new version and deletes nothing |
| Agent registry: 18 main agents, sub-agents, old IDs mapped | Done: 18 agents, 113 sub-agents, 18 shared components; A01–A11 mapped |
| Operating modes with enforced permissions | Done: AUTO, MANUAL, HYBRID (default), CUSTOM |
| Central settings and pinned versions | Done: `backend/constraints.txt` used by Dockerfile and CI |
| The 8 work statuses | Done, shown on every step |
| Practise one rollback | Done, on a copy of the database holding old projects |

## Acceptance test

| Check | Result | Evidence |
|---|---|---|
| A project is created and its tasks are assigned to a named agent | PASS | every step shows its responsible agent ([screenshot](screenshots/30-decision.png)) |
| Status and errors are visible | PASS | step status, hold reason, and error on each step ([screenshot](screenshots/20-uncleared-stopped.png)) |
| Permissions hold | PASS | editor and viewer get 403 on all 8 owner actions (`test_only_the_owner_controls_the_work`); agents cannot write outside their folders; a changed original stops the project |
| Live project, silent footage | PASS, finished | all 7 owner decisions in the browser |
| Live project, quiet footage (about −61 LUFS) | PASS, finished | delivered at −15.0 LUFS ([renders-independent.log](logs/renders-independent.log)) |
| Live project, no sound track | PASS, finished | silent render accepted as intended |
| Live project, 3 clips (one without sound) | PASS, finished | the render contains all 3 shots ([frames](screenshots/90-render-frames.png)) |
| Live project, footage without a licence | PASS: stops with "PENDING rights block final rights approval", finishes after the licence is recorded and "Check rights again" | [stopped](screenshots/20-uncleared-stopped.png), [form](screenshots/21-licence-form.png) |
| Full test suite on PostgreSQL | PASS: 462 passed, 1 skipped (covered by the PostgreSQL-marked tests) | [log](logs/suite-postgres-full.log) |
| PostgreSQL integration tests | PASS: 8 of 8 | [log](logs/suite-postgres-marked.log) |
| Full suite, SQLite | PASS: 463 passed | [log](logs/suite-sqlite-full.log) |
| Migration: upgrade, check, downgrade to base, upgrade, check | PASS | [migration.log](logs/migration.log) |
| Frontend lint, type-check, production build | PASS | |

Before this phase, none of 6 live audit projects finished. In this run, every live project finished or stopped
with a clear reason. The 3 projects that had failed during the audit continue after "Try again".

### Browser run (all actions through the dashboard, as the owner)

```
new project without footage   waits: "waiting for footage: import media into the project"   ok
silent / quiet / no sound / multi-clip   all seven decisions → COMPLETED                     ok
render download and manual delivery zip while logged in                                     ok
uncleared footage   stops at rights review → licence → check again → COMPLETED              ok
request changes without a comment is refused; with a comment, version rev1 is offered        ok
reject → "Try again" → COMPLETED; "Start again from Color" asks for the color decision again ok
AUTO   asks the owner when the color agent reports a shot mismatch                          ok
AUTO   otherwise runs alone to the rights review, then asks for rights, render, package, publish ok
MANUAL nothing runs until Start; first decision after 5 starts                              ok
Agents page lists 18 agents / 113 sub-agents; switching agent 4 off holds its step, on continues ok
3 projects that failed before Phase 1 continue after "Try again"                             ok
no server errors or page crashes in the browser; approvals and agents pages fit a phone     ok
```

### Rollback rehearsal

On a copy of the database (20 projects, including the audit's old projects and this phase's live projects):
schema rolled back one step, then the **pre-Phase-1 code** started against it, logged in, listed all
20 projects and opened every one ([rollback.log](logs/rollback.log)). The upgrade and downgrade of the
old projects left their tasks byte-identical (same checksum, [migration.log](logs/migration.log)).

To roll back for real: stop the services, back up the database, `alembic downgrade 0004_schema_consistency`,
deploy the `pre-phase-1` code. Projects created in AUTO, MANUAL or CUSTOM mode go back to the old behaviour (HYBRID).

## Defects fixed

From the audit:

- Silent audio measured as −∞ and crashed the audio agent; quiet recordings were cleaned into silence.
- Only the first clip's loudness was used for every clip; only the first five clips were processed.
- Raw camera video could be placed as music.
- Invented values: best-shot score, "verified" Fusion templates, the pre-render resolution.
- A misconfigured AI provider silently fell back to the mock; AI cost and tokens were never recorded.
- Projects without sound could not reach post-render QC; a silent render failed QC.
- Test renders used only the first clip.
- Uncleared footage could be rendered through the manual render button.
- The final rights review could not be turned down.

Found during this phase:

- **Stereo loudness was read 3 LU too low**, so deliveries would have been 3 dB too loud.
- A licence expiry given as a plain date was ignored.
- Requesting changes at the publish decision stranded the project.
- A new project failed at the media scan before the owner could import footage.
- Requesting changes on audio cancelled the unrelated graphics step running in parallel.
- Version labels grew with every revision (`.rev1.rev1…`).
- **Dashboard pages returned HTTP 500 at random.** The page refreshes every 5 s and the API closed idle
  connections after exactly 5 s. API keep-alive is now 75 s (Dockerfile and compose).
- Downloads from the dashboard returned 401, because a plain link does not send the login.
- Pages showed the first, replaced version of a step after a revision; stage numbers in texts were wrong.
- Windows file paths were shown in full instead of the file name.
- The background worker had no route to the internet in `docker-compose.yml`, so a real AI provider could not be reached.
- "Pending approvals" on the dashboard counted projects rather than decisions.

## What changed

**Backend.** Agents A02–A10 fixes; `app/workflow/modes.py` (operating modes, the single list of gates that are
never automatic); `app/workflow/qc_status.py` (8 statuses); `app/agents/catalog.py` (registry);
`app/agents/permissions.py` (folder, original-file and switch-off checks around every run); `machine.py`
(retry, restart, start, holds, revisions); new routes: `GET /approvals/pending`, `POST /tasks/{id}/start`,
`POST /tasks/{id}/retry`, `PATCH /tasks/{id}/mode`, `PATCH /projects/{id}/mode`, `POST /projects/{id}/restart`,
`GET /agents/catalog`, `PATCH /agents/catalog/{id}`, `GET /dashboard/licences`. Migration `0005` adds columns
and one table only; nothing is dropped or renamed.

**Frontend.** Decision cards (approve, request changes with a required comment, reject) on the project page and
the Approvals page; licence form, per file or per folder; Try again, Start, Start again; mode selectors for
project, step and agent; Agents page with the full registry; authenticated downloads; shared styles for the
classes the pages already used (several pages were unstyled).

**Operations.** `backend/constraints.txt` pins all 92 packages at the versions tested; CI also runs on
`phase/**` branches and installs with the pins.

Operating modes in one line each:

- **HYBRID** (default, and how every existing project behaves): agents run, the owner decides at every gate.
- **AUTO**: plan, color and audio approve themselves only when the agent reported nothing. Rights, final render,
  package and publishing always wait for the owner. An automatic approval is never shown as the owner's.
- **MANUAL**: nothing runs until the owner presses Start.
- **CUSTOM**: each agent follows the mode set for it on the Agents page.

## Updated architecture

```mermaid
flowchart LR
  Owner([Owner]) --> UI[Dashboard<br/>decisions · licences · modes · agents]
  UI -->|JWT| API[FastAPI]
  API --> WF[Workflow engine<br/>24 stages · 7 gates]
  WF --> Modes[Operating modes<br/>AUTO · HYBRID · MANUAL · CUSTOM]
  WF --> Perm[Permission checks<br/>folders · originals · switched off · cost cap]
  Perm --> Agents[11 workers A01–A11]
  Agents --> Cat[Registry<br/>18 agents · 113 sub-agents · 18 shared]
  Agents --> Media[FFmpeg · loudness · scene detection]
  Agents --> AI[AI client<br/>usage and cost recorded]
  WF --> DB[(PostgreSQL)]
  Worker[Worker loop] --> WF
  Res[Resolve Controller<br/>Mac, not tested] -. polls .-> API
```

## Not verified (honest list)

- **DaVinci Resolve**: not tested; needs the Mac mini (Phase 4). Renders in this phase are the test renderer.
- **A real AI provider**: all runs used the mock provider. Choosing one is your decision (Phase 5).
- **Docker Compose**: the files were changed but the stack was not started, because your Docker database has no backup yet.
- **GitHub CI**: it cannot run while the GitHub account's billing is locked.
- **Publishing to platforms**: not touched. Manual delivery only.
- Sub-agents: 7 of 113 are VERIFIED by a test, 3 are completed but not verified, 19 are in progress, 84 not started.
  No agent is marked OWNER APPROVED: only you can set that.

## Known limitations

- Test renders contain no music; loudness is measured on the first 5 minutes; "true peak" is a sample-peak approximation;
  the duplicate check compares one frame per clip.
- The Approvals page lists every past decision on one page; it gets long (paging is in Phase 2).
- A gate that is waiting for you shows as "COMPLETED — NOT VERIFIED" in the step list; the decision card above it is what to act on.
- Logins are still kept in the browser's local storage (safer storage is Phase 2).

## Backup status

- Before any change: full git bundle, checksums and a private copy of `.env` in the backup folder outside the repository (made during the audit).
- Local git tag `pre-phase-1` marks the starting point. `main` is untouched.
- All tests ran on separate scratch databases; your Docker database was not touched.

## Pending, and next phase

Phase 2 (dashboard): Approval Center with previews, project/agent/task/error pages, pause, stop, reassign,
cost page, safer login storage, per-user limits, browser tests on desktop and phone.

Decisions still needed from you are listed in [../CHECKLIST.md](../CHECKLIST.md).
