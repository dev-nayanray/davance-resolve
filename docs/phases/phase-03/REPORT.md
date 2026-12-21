# Phase 3: Shared infrastructure. Work report

Branch: `phase/03-shared-infrastructure`, starting from `f49fc24` (Phase 2).
Date: 2026-12-21. Status: **acceptance test passed**, with the exceptions listed under "Not verified".
Plan: [PLAN.md](PLAN.md).

## What Phase 3 had to deliver

| Plan item | Result |
|---|---|
| 1. Manual-work lock | Done. "Work by hand" on a step: no agent runs it, nothing restarts over it, and the step shows who holds it, until when, and their note. The owner may lock any unfinished step; an editor only a step assigned to them. Released by the holder or the owner, or automatically after 4 hours (`MANUAL_LOCK_HOURS`) |
| 2. Version compare | Done. Any two versions of the same step can be compared field by field on the step page. Going back is still "Start again from an earlier step", which makes a new version and deletes nothing |
| 3. Licence registry | Done. Library → Licences: every file's licence across all projects, with warnings for no licence, blocked, expired, expiring within 30 days, unreadable expiry date, non-commercial, cleared without evidence, and attribution licences without a credit |
| 4. Media library | Done. Library → Files: search every project by name, kind and rights; "Same file twice" finds identical files (same checksum) across projects |
| 5. LUT library | Done. Library → LUTs reads the `.cube` files in one folder (`LUT_LIBRARY_DIR`), checks each one, and shows for every LUT the color step can suggest whether it is built into Resolve, found, missing or broken |
| 6. Camera profiles | Done. The color step reads the picture profile (S-Log3, S-Log2, LogC, C-Log, V-Log, F-Log, N-Log, BMD Film, Apple Log, HLG, PQ, Rec.709) from each file's own metadata, says how sure it is, and suggests a log conversion LUT only when every clip is in that same log curve |
| 7. Backup and restore | Done. `python -m scripts.backup` writes a database dump plus a manifest (row counts, schema version, every media file with its checksum). `python -m scripts.restore` restores **only into a new, empty database** and compares the counts. It never writes over a database |

## Acceptance test

| Check | Result | Evidence |
|---|---|---|
| Owner locks a step that is waiting for media; media and licence arrive; 12 s later the work has not moved past that step and nothing reached a decision | PASS | [screenshot](screenshots/01-owner-lock.png), [browser log](logs/browser_acceptance.log) |
| The locked step shows "Being worked on by hand by Owner until … · <note>" instead of the usual hold text | PASS | [screenshot](screenshots/01-owner-lock.png) |
| "Start again" from an earlier step is refused while a later step is locked ("… is being worked on by hand; release its lock first") | PASS | [screenshot](screenshots/02-restart-refused.png), `test_nothing_replaces_a_step_that_is_being_worked_on_by_hand` |
| Release: the work continues to the editing plan decision | PASS | browser log |
| A running step cannot be locked (stop it first); a finished step or an owner decision cannot be locked | PASS | `test_a_running_or_finished_step_cannot_be_locked`. A stopped step already refuses a late agent result (Phase 2 test `test_stopping_a_running_step_refuses_its_late_result`), so a lock can never be overwritten by a run that was in progress |
| An editor locks only a step assigned to them; someone else's lock is refused; only the holder or the owner releases; a viewer cannot lock | PASS | [editor](screenshots/06-editor-lock.png), [task list](screenshots/07-tasks-lock.png), `test_an_editor_locks_only_their_own_step_and_only_the_holder_or_owner_releases` |
| Locking again renews; an expired lock releases itself and the step runs | PASS | `test_locking_again_renews_and_an_expired_lock_lets_the_step_run` |
| Compare: changed, added and removed fields listed exactly; steps from another project or stage refused | PASS | `test_compare_lists_every_added_removed_and_changed_field`, `test_two_versions_of_a_step_can_be_compared_and_other_steps_cannot`, [screenshot](screenshots/05-compare-versions.png) |
| Each licence warning raised on a crafted file; none on a clean one; problems listed first | PASS | `test_each_licence_problem_is_reported_and_a_clean_licence_has_none`, `test_licence_registry_lists_problems_first_and_can_hide_the_rest`, [screenshot](screenshots/09-library-licences.png) |
| Library search by name / kind / rights; the same file in several projects found by checksum | PASS | `test_library_search_filters_and_finds_the_same_file_in_two_projects`, [files](screenshots/08-library-files.png), [same file twice](screenshots/10-library-duplicates.png) |
| LUT folder with a good 3D LUT, a good 1D LUT, one in a subfolder and a damaged one ("has 4000 rows of values; a 3D LUT of size 17 needs 4913"); missing LUTs shown as missing | PASS | `test_lut_files_are_checked_and_matched_to_the_recommended_names`, `test_without_a_lut_folder_the_owner_supplied_luts_are_shown_as_missing`, [screenshot](screenshots/11-library-luts.png) |
| Two clips tagged S-Log3: the color decision shows "Sony S-Log3 · medium · metadata says 'S-Log3'" for each shot and suggests the Sony-SLog3 LUT first | PASS | [screenshot](screenshots/03-color-picture-profile.png), `test_profiles_come_from_the_files_own_metadata` |
| Dark Rec.709 footage no longer gets a log LUT; S-Log3 footage gets its own; clips in different profiles get no log LUT | PASS | `test_dark_standard_footage_no_longer_gets_a_log_lut_and_slog3_footage_gets_its_own`, `test_a_log_lut_is_suggested_only_for_footage_that_is_in_that_log_curve` |
| Backup of a copy of the live data (PostgreSQL): 14 tables, 2599 rows, 76 media files, 0 missing, 0 checksum mismatches | PASS | [log](logs/backup_restore.log) |
| Restore into a new database: same schema version, 0 differences in 14 tables, 76 of 76 media files present | PASS | [log](logs/backup_restore.log) |
| Restore into a database that already has tables (the restored one, and the live copy itself) is refused, exit code 1 | PASS | [log](logs/backup_restore.log), `test_postgres_backup_command_restores_into_a_new_database_only` |
| Backup and restore on SQLite | PASS | `test_a_backup_restores_into_a_new_database_with_the_same_rows`, `test_the_backup_command_and_the_restore_command` |
| Viewer on a phone (390 px): no "Work by hand", Library tabs with no sideways scrolling | PASS | [files](screenshots/12-phone-library.png), [licences](screenshots/13-phone-licences.png), [LUTs](screenshots/14-phone-luts.png) |
| Full suite, SQLite | PASS: 497 passed (the 9 PostgreSQL-only tests run in the next row) | [log](logs/pytest_sqlite.log) |
| Full suite on PostgreSQL, run the way CI runs it | PASS: migration cycle and `alembic check` clean; PostgreSQL tests 9 of 9 (including the new backup command test); the rest 496 passed, 1 skipped | [log](logs/pytest_postgres.log) |
| Migration 0007 on a copy holding 32 projects / 456 steps: upgrade, `alembic check`, downgrade, upgrade | PASS: data unchanged (same checksum) after each step | [log](logs/migration_0007.log) |
| Rollback rehearsal: Phase 2 code on the rolled-back database and on the new one; Phase 3 code on the new one | PASS: 32 of 32 projects open in every case | [log](logs/rollback_rehearsal.log) |
| Frontend lint, type-check, production build | PASS | [log](logs/frontend_checks.log) |

Browser test: 28 of 28 checks passed as owner, editor and viewer, at 1280 px and 390 px, plus a 2-check
follow-up after the task-list fix below (2 of 2). The browser console showed
only `/auth/refresh` answering 401 on the sign-in page (how the page learns nobody is signed in yet) and the 409
the test provokes on purpose when it tries "Start again" over a locked step.

## Found and fixed during this phase

- **Dark footage was given a log LUT.** The color step suggested "Rec709-Log" for any clip darker than average,
  in both the real analysis and the mock AI. A dark Rec.709 clip treated as log comes out washed out. The rule is
  removed; a log LUT is now suggested only when the file's own metadata says it is log.
- **Licences: "no licence recorded yet" on files that had one.** A licence the owner had entered, but that the
  rights step had not checked yet (for example in a MANUAL project), was reported as missing. It now says
  "licence recorded, not yet checked by the rights step". (Found from a screenshot; a test now covers it.)
- **Library on a phone was 616 px wide.** The LUT folder path in a heading could not wrap. (Found by the browser test.)
- **The task list showed a locked step twice over**: the lock note and also "On hold: someone is working on this
  step by hand". It now shows only the lock note, like the project page and step page. (Found from a screenshot.)
- **Lock route answered 500 for an unknown step** when used by the owner. It now answers 404. (Found by the route smoke test.)
- Picture-profile patterns were tightened so that words like "vlog" or "magic log" in a file's comment are not read
  as V-Log or a log curve (tests included).

## What changed

**Backend.** Migration `0007` adds four nullable columns to `tasks` (`locked_by`, `locked_at`, `lock_expires_at`,
`lock_note`); nothing is dropped or renamed. `machine.py`: `lock_task`, `unlock_task`, `lock_info`, a new hold reason
"someone is working on this step by hand", and "Start again" refuses while a step in its range is locked.
New modules: `workflow/compare.py`, `media/luts.py`, `media/camera.py`, `ops/backups.py`; new commands
`scripts/backup.py`, `scripts/restore.py`. New routes: `POST /tasks/{id}/lock`, `DELETE /tasks/{id}/lock`,
`GET /tasks/{id}/compare`, `GET /library/assets`, `GET /library/duplicates`, `GET /library/licences`, `GET /library/luts`.
New settings: `LUT_LIBRARY_DIR` (no default; without it only Resolve's built-in LUTs count as available),
`MANUAL_LOCK_HOURS` (default 4). The color step (A04) records each shot's picture profile.

**Frontend.** New Library page (Files, Licences, Same file twice, LUTs) in the navigation. "Work by hand" / "Release"
and the lock note on the project page, step page and task list. "Compare with shown" on each older version.
The color decision shows a picture-profile table.

## Updated architecture

```mermaid
flowchart LR
  Owner([Owner]) --> UI[Dashboard<br/>approvals · tasks · library · costs]
  Editor([Editor]) --> UI
  Viewer([Viewer]) --> UI
  UI --> API[FastAPI]
  API --> WF[Workflow engine<br/>24 stages · 7 gates<br/>pause · stop · assign · lock]
  API --> Lib[Library<br/>search · same file twice · licences]
  API --> LUT[LUT folder check]
  WF --> Agents[11 workers A01–A11]
  Agents --> Cam[Camera profiles<br/>from file metadata]
  Cam --> LUT
  WF --> DB[(PostgreSQL)]
  Ops[backup / restore commands] --> DB
  Ops --> Media[(Project media)]
  Worker[Worker loop] --> WF
  Res[Resolve Controller<br/>Mac, not tested] -. collects commands .-> API
```

## Not verified (honest list)

- **DaVinci Resolve**: not tested; needs the Mac mini (Phase 4). That includes whether Resolve applies the suggested LUTs.
- **Real camera files**: the picture-profile test used clips tagged by FFmpeg, not files from real cameras.
  A camera that does not write its profile into the file is reported as "unknown", never guessed.
- **Storing backups away from this computer**: the backup command writes to a folder you choose. Where copies
  should go (external drive, NAS, cloud) is your decision; nothing is sent anywhere.
- **Docker Compose**: not started, because your Docker database has no backup yet. The new backup command can make
  that backup once you say yes.
- **GitHub CI**: cannot run while the GitHub account's billing is locked. The PostgreSQL run above repeats CI's steps locally.
- **A real AI provider**: all runs used the mock provider.

## Known limitations

- **Asking for changes on the color plan gave the same plan.** The color step is rule-based and does not read the
  owner's comment, so the second version was identical ("0 fields changed"; see the compare screenshot). The compare
  view itself is shown working on changed versions by the tests. Using the comment is AI work (Phase 5 onward).
- A lock expires after 4 hours unless renewed (press "Work by hand" again). This is so a forgotten lock cannot stop a project for good.
- The LUT check reads the file's structure and values; it does not judge how a LUT looks.
- The LUTs tab shows the server's LUT folder path to anyone signed in.
- Error messages for a locked step use the internal step name (for example `MEDIA_SCAN`), as other step messages already do.
- The step history shows "by 1" (a user number) where a person acted; names come later.

## Rollback

Stop the services, back up the database (now: `python -m scripts.backup`), `alembic downgrade 0006_pause_and_assignment`,
deploy the Phase 2 code (`f49fc24`). Locks are lost; nothing else changes. Rehearsed above.

## Backup status

All tests ran on separate scratch databases; your Docker database was not touched. `main` is untouched.

## Next phase

Phase 4 (DaVinci Resolve) needs the Mac mini with Resolve. Without it, I can prepare and test what does not need
Resolve itself (the command queue, the controller's checks, error handling); everything that needs Resolve stays NOT VERIFIED.

Decisions still needed from you are listed in [../CHECKLIST.md](../CHECKLIST.md).
