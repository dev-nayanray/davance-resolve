# Phase checklist

One branch per phase, `phase/NN-name`. A phase is marked done only when its acceptance test passed;
anything that could not be tested is listed as NOT VERIFIED in that phase's report.

| Phase | Branch | Status | Report |
|---|---|---|---|
| 0 Audit, plan, backup | — | Done, approved | audit report (outside the repository) |
| 1 Core foundation | `phase/01-core-foundation` | **Acceptance passed** (Resolve, real AI, Docker, CI not verified) | [phase-01/REPORT.md](phase-01/REPORT.md) |
| 2 Dashboard | `phase/02-dashboard` | **Acceptance passed** (Resolve, real AI, Docker, CI not verified) | [phase-02/REPORT.md](phase-02/REPORT.md) |
| 3 Shared infrastructure | `phase/03-shared-infrastructure` | **Acceptance passed** (Resolve, real camera files, off-site backups, Docker, CI not verified) | [phase-03/REPORT.md](phase-03/REPORT.md) |
| 4 DaVinci Resolve | `phase/04-davinci-resolve` | Next; the parts that need Resolve need the Mac mini | |
| 5 Research agent | | Not started; needs your choice of AI provider | |
| 6 Agents 1–3 | | Not started | |
| 7 Agents 4–6 | | Not started | |
| 8 Agents 7–9 | | Not started; voice needs your decision | |
| 9 Agents 10–12 | | Not started | |
| 10 Photo agents 13–18 | | Not started; needs your choice of photo software | |
| 11 Integration | | Not started | |
| 12 Optimization and deployment | | Not started | |

## Phase 1 items

- [x] Audit defects fixed, each with a test that failed first
- [x] Defects found during the work fixed (stereo loudness, plain-date expiry, publish change request, waiting for footage, parallel step, version labels, random HTTP 500, downloads, worker network)
- [x] Approve / Request changes / Reject in the dashboard
- [x] Licence form (per file and per folder) and "Check rights again"
- [x] Try again, Start, Start again from a step
- [x] Registry: 18 agents, 113 sub-agents, 18 shared components, A01–A11 mapped
- [x] AUTO / MANUAL / HYBRID / CUSTOM, per project, agent and step
- [x] Permission checks: folders, originals, switched-off agents, cost cap, owner-only actions
- [x] Eight work statuses on every step
- [x] Pinned dependency versions in Docker and CI
- [x] Migration up/down cycle and rollback to the old code rehearsed
- [x] Full suite on SQLite and PostgreSQL; live browser projects
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 2 items

- [x] Approval Center: previews (frames, color before/after, audio, video) and facts for every decision; filter by project; paging
- [x] Pause / resume a project; stop a step with a reason; assign a step to an editor
- [x] Pages: tasks, step detail (result, versions, history), agent detail, costs, errors with links, honest Resolve page
- [x] Sign-in kept in an httpOnly cookie, nothing in local storage; sign out
- [x] Request limits per person; lock one account after 5 wrong passwords
- [x] Migration 0006 cycle and rollback to the Phase 1 code rehearsed
- [x] Full suite on SQLite and PostgreSQL; browser test as owner, editor and viewer, on desktop and phone
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)
- [ ] Secure cookie over HTTPS: NOT VERIFIED (no HTTPS setup here)

## Phase 3 items

- [x] Manual-work lock: "Work by hand" / "Release", note, expiry, owner or assigned editor; worker and "Start again" respect it
- [x] Compare two versions of a step field by field
- [x] Licence registry with warnings (missing, blocked, expired, expiring in 30 days, non-commercial, no evidence, no credit)
- [x] Media library: search across projects; the same file in several projects
- [x] LUT library: reads and checks the `.cube` files in one folder; recommended LUTs shown as built in, found, missing or broken
- [x] Camera picture profiles from the file's metadata; log LUT only for log footage (dark Rec.709 no longer gets one)
- [x] Backup and restore commands; restore only into a new, empty database
- [x] Migration 0007 cycle and rollback to the Phase 2 code rehearsed
- [x] Full suite on SQLite and PostgreSQL; browser test as owner, editor and viewer, on desktop and phone
- [ ] Real camera files: NOT VERIFIED (FFmpeg-tagged test clips only)
- [ ] Backups stored away from this computer: NOT VERIFIED (needs your choice of place)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Decisions needed from you

1. Is there real data in the Docker database? If yes, may I back it up (with the new `scripts.backup` command) before Docker is touched?
2. The GitHub repository is public, but the README says "Proprietary". Should it be private?
3. GitHub CI cannot run until the account's billing lock is cleared.
4. Which DaVinci Resolve version runs on the Mac mini / Studio? (Phase 4)
5. Is there a document 001? Only 002, 003 and 004 were provided.
6. Which AI provider, and what monthly budget? (Phase 5; paid, so not chosen without you)
7. Which photo software? (Phase 10)
8. Where should backup copies be kept (external drive, NAS, a cloud service)? (Phase 3; nothing is sent anywhere until you choose)
