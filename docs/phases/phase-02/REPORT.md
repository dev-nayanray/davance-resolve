# Phase 2: Dashboard. Work report

Branch: `phase/02-dashboard`, starting from `ad4e709` (Phase 1).
Date: 2026-12-21. Status: **acceptance test passed**, with the exceptions listed under "Not verified".

## What Phase 2 had to deliver

| Plan item | Result |
|---|---|
| Approval Center with previews of what is being approved | Done. Every decision shows pictures, sound or video, plus its facts as a table |
| Project, agent, step and error pages | Done: new step list, step page, agent page; errors link to their project and step |
| Pause a project, stop a step, assign a step to a person | Done (owner only). Stopping never deletes anything; a stopped step can be tried again |
| Cost page | Done: total, per project, per agent, per AI model, cost limits |
| Safer sign-in storage | Done: the long-lived sign-in is an httpOnly cookie; the short-lived one stays in memory only |
| Limits per person instead of per address | Done, plus a lock on one account after 5 wrong passwords in 15 minutes |
| Honest Resolve page | Done: shows only what the server can know (its command queue); no invented numbers |
| Browser tests on desktop and phone, with each role | Done: 39 checks as owner, editor and viewer, at 1280 px and 390 px |

## Acceptance test

| Check | Result | Evidence |
|---|---|---|
| Sign-in: no token in the page's storage, cookie is httpOnly + SameSite=Strict, survives a reload, sign-out removes it | PASS | [browser log](logs/browser_acceptance.log) |
| Pause: new steps wait with "the project is paused by the owner"; nothing reaches a decision; Resume continues | PASS | [screenshot](screenshots/01-paused.png) |
| A step that was already running when the project was paused finishes | PASS | `test_a_step_that_is_already_running_finishes_after_pause` |
| Previews: editing plan frames, color before/after, audio mix, final render video | PASS: 3 frames, 3 pairs, a 1.5 MB WAV, a 13.9 MB MP4 that the browser loaded | [plan](screenshots/02-preview-editing-plan.png), [color](screenshots/03-preview-color.png), [audio](screenshots/04-preview-audio.png), [render](screenshots/05-preview-final-render.png) |
| A changed preview link is refused; only media files inside the project can be previewed | PASS | browser log; `test_a_changed_or_expired_preview_link_is_refused`, `test_only_media_inside_the_project_can_be_previewed` |
| Stop: the step shows "stopped by the owner: <reason>" and Try again; a late result from the stopped run is refused | PASS | [screenshot](screenshots/09-stopped.png), `test_stopping_a_running_step_refuses_its_late_result` |
| Assign: the editor sees "assigned to you", may start or retry only that step, sees no owner controls | PASS | [assigned](screenshots/06-assigned.png), [editor's list](screenshots/07-editor-my-tasks.png), [editor started](screenshots/08-editor-started.png) |
| Viewer on a phone: no Approvals link, no decision cards, no owner buttons, no sideways scrolling | PASS | [project](screenshots/21-phone-project.png), [tasks](screenshots/22-phone-tasks.png) |
| Step page, task list, agent page, cost page, errors, Resolve, approvals filter | PASS | screenshots 10–16 |
| The step page and task list show the same status as the project page | PASS | `test_task_pages_show_the_same_status_as_the_project_page` |
| Owner-only actions refused for editor and viewer (pause, resume, stop, assign, user list) | PASS | `test_owner_actions_stay_owner_only` |
| Full suite, SQLite | PASS: 480 passed (the 8 PostgreSQL-only tests run in the next row) | [log](logs/pytest_sqlite.log) |
| Full suite on PostgreSQL, run the way CI runs it | PASS: migration cycle and `alembic check` clean; PostgreSQL tests 8 of 8; the rest 479 passed, 1 skipped | [log](logs/pytest_postgres.log) |
| Migration 0006: upgrade, `alembic check`, downgrade, upgrade, check, on a copy holding 20 projects / 331 steps | PASS: data unchanged (same checksum) after upgrade and after downgrade | [log](logs/migration_0006.log) |
| Rollback rehearsal: Phase 1 code on the rolled-back database, and on the new one | PASS: 20 of 20 projects open in each case | [log](logs/rollback_rehearsal.log) |
| Frontend lint, type-check, production build | PASS | [log](logs/frontend_checks.log) |

The only messages in the browser console were `/auth/refresh` answering 401 on the sign-in page, which is how the
page learns that nobody is signed in yet.

## Found and fixed during this phase

- A stopped step disappeared from the project page, because every cancelled step was treated as an old version.
  It now stays visible with its reason and Try again until a newer version exists. (Found by the browser test.)
- The step page and the task list labelled a stopped step "NOT STARTED" and never showed "OWNER APPROVED".
  All three views now use the same rule. (Found from a screenshot; a test now covers it.)
- The Tasks page could show the wrong list: a slow answer for the previous filter replaced the answer for the
  new one ("only steps assigned to me" showed every step). Out-of-date answers are now ignored. (Found by the browser test.)
- After signing out, an open page still sent one request that could only fail. It now stops before sending.
- The old Resolve page showed "Pending Commands 0" and "17 commands" without measuring anything. The controller
  allows 21 commands; the page now shows the real queue and says plainly that nothing was tested on a real Resolve.

## What changed

**Backend.** Migration `0006` adds two nullable columns (`projects.paused_at`, `tasks.assigned_to`); nothing is
dropped or renamed. `machine.py`: pause, resume, stop, assign. New `app/media/preview.py`: preview files for each
decision, served by signed links that expire after one hour. New routes: `GET /tasks`, `GET /tasks/{id}`,
`POST /tasks/{id}/stop`, `PATCH /tasks/{id}/assign`, `POST /projects/{id}/pause`, `POST /projects/{id}/resume`,
`GET /users`, `GET /dashboard/costs`, `GET /dashboard/resolve`, `GET /media/preview`, `POST /auth/logout`.
Sign-in sets the httpOnly cookie; request limits count each signed-in person separately.

**Frontend.** New pages: Tasks, step page, agent page, Costs. Rewritten: navigation (role-aware, Sign out), Errors,
Resolve. Project page: Pause/Resume, Stop with a reason, Assign, each step links to its page. Approvals: previews,
facts tables, filter by project, "Show more". The sign-in is no longer kept in local storage; old copies are removed.

## Updated architecture

```mermaid
flowchart LR
  Owner([Owner]) --> UI[Dashboard<br/>approvals with previews · tasks · agents · costs · errors]
  Editor([Editor]) --> UI
  Viewer([Viewer]) --> UI
  UI -->|access token in memory<br/>refresh in httpOnly cookie| API[FastAPI<br/>limits per person]
  UI -->|signed link, 1 hour| Prev[Preview files<br/>frames · before/after · audio · video]
  API --> WF[Workflow engine<br/>24 stages · 7 gates<br/>pause · stop · assign]
  WF --> Modes[Operating modes]
  WF --> Perm[Permission checks]
  Perm --> Agents[11 workers A01–A11]
  WF --> DB[(PostgreSQL)]
  Worker[Worker loop] --> WF
  Res[Resolve Controller<br/>Mac, not tested] -. collects commands .-> API
```

## Not verified (honest list)

- **DaVinci Resolve**: not tested; needs the Mac mini (Phase 4).
- **A real AI provider**: all runs used the mock provider, so every cost shown is $0. The cost page is tested
  with recorded amounts, not with a real bill.
- **Docker Compose**: not started, because your Docker database has no backup yet.
- **GitHub CI**: cannot run while the GitHub account's billing is locked. The PostgreSQL run above repeats CI's steps locally.
- **The secure cookie flag over HTTPS**: tested only over plain HTTP on this computer. In production
  (`APP_ENV=production`) the cookie is marked Secure by default, so the dashboard must be served over HTTPS.
- **Browsers other than Chrome**: the browser test used Chrome only.

## Known limitations

- A preview link works for one hour for anyone who has it, without signing in (a video player cannot send the
  sign-in). Links are signed and cover only media files inside the project folder.
- The color "after" picture is an approximation made with FFmpeg; the real grade is made in Resolve.
- A stopped step is labelled CANCELLED.
- The Errors page still lists errors from before Phase 1 (they are kept on purpose; their causes were fixed in Phase 1).
- On a phone, the navigation scrolls sideways inside its own bar.

## Rollback

Stop the services, back up the database, `alembic downgrade 0005_agent_settings_and_modes`, deploy the Phase 1 code
(`ad4e709`). Pauses and assignments are lost; nothing else changes. Rehearsed above.

## Backup status

All tests ran on separate scratch databases; your Docker database was not touched. `main` is untouched.

## Next phase

Phase 3 (shared infrastructure): media library and search, version history with compare and rollback, backup and
restore, camera profiles, LUT library, licence registry, and a lock while someone is working on a step by hand.

Decisions still needed from you are listed in [../CHECKLIST.md](../CHECKLIST.md).
