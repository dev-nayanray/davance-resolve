# Phase checklist

One branch per phase, `phase/NN-name`. A phase is marked done only when its acceptance test passed;
anything that could not be tested is listed as NOT VERIFIED in that phase's report.

| Phase | Branch | Status | Report |
|---|---|---|---|
| 0 Audit, plan, backup | — | Done, approved | audit report (outside the repository) |
| 1 Core foundation | `phase/01-core-foundation` | **Acceptance passed** (Resolve, real AI, Docker, CI not verified) | [phase-01/REPORT.md](phase-01/REPORT.md) |
| 2 Dashboard | `phase/02-dashboard` | **Acceptance passed** (Resolve, real AI, Docker, CI not verified) | [phase-02/REPORT.md](phase-02/REPORT.md) |
| 3 Shared infrastructure | `phase/03-shared-infrastructure` | **Acceptance passed** (Resolve, real camera files, off-site backups, Docker, CI not verified) | [phase-03/REPORT.md](phase-03/REPORT.md) |
| 4 DaVinci Resolve | `phase/04-davinci-resolve` | **Acceptance passed against the stand-in** (real Resolve on the Mac mini, Docker, CI not verified) | [phase-04/REPORT.md](phase-04/REPORT.md) |
| 5 Research agent | `phase/05-research` | **Acceptance passed with the built-in rules** (real AI provider, live Wikipedia fetch, Docker, CI not verified) | [phase-05/REPORT.md](phase-05/REPORT.md) |
| 6 Agents 1–3 | `phase/06-agents-1-3` | **Acceptance passed on test clips** (agreement with your ~100 labelled shots, real camera files, Docker, CI not verified) | [phase-06/REPORT.md](phase-06/REPORT.md) |
| 7 Agents 4–6 | `phase/07-agents-4-6` | **Acceptance passed on test clips against the Resolve stand-in** (the Sendai sample, real Resolve, your own recordings, Docker, CI not verified) | [phase-07/REPORT.md](phase-07/REPORT.md) |
| 8 Agents 7–9 | | Next; voice needs your decision | |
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

## Phase 4 items

- [x] Controller and probe use only Resolve's published scripting API; a strict stand-in refuses anything else
- [x] Resolve 20 or later; the controller runs only on the version the probe passed on
- [x] Probe: 14 required checks, 4 optional features, capability matrix, report shown on the Resolve page
- [x] `PATH_MAP` for a server that sees other paths; unmapped paths refused
- [x] Conform before render: CDL, conversion LUT, Text+ title, cleaned audio, markers; safe to repeat
- [x] Hand steps stop the render; Try again with the same list renders
- [x] Render length checked against the plan; Resolve quitting mid-render goes to review, nothing re-queued
- [x] Migration 0008; full suite on SQLite and PostgreSQL; browser test on desktop and phone
- [ ] Probe on the real Resolve on the Mac mini: NOT VERIFIED (needs you to run it; see the report)
- [ ] Grades and titles in rendered pixels: NOT VERIFIED (the stand-in does not draw them)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 5 items

- [x] AI monthly spending limit: reserved before each call, a ledger, refusals fall back to the rules; no default price for unknown models
- [x] Source registry with every blueprint field; Wikipedia fetch (off by default)
- [x] Findings quote their sources word for word, checked by code; made-up quotes rejected
- [x] Fact, interpretation, legend and disputed shown apart; uncertain separate; reviews by people
- [x] Copyright check per licence; credits listed
- [x] Versioned reports, Markdown export, saved to the project on approval, research library
- [x] Only approved research reaches the agents; the SEO description carries the credits
- [x] Migration 0009; full suite on SQLite and PostgreSQL; browser test as owner, editor and viewer, on desktop and phone
- [ ] Real AI provider: NOT VERIFIED (needs your choice of provider and monthly limit)
- [ ] Live Wikipedia fetch: NOT VERIFIED (switched off; tested with recorded answers)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 6 items

- [x] Agent 1: production plan (direction, script outline from approved research only, storyboard, schedule); the Plan page follows the research approved now
- [x] Agent 2: camera, picture profile and technical fields from the file, each with its source; "unknown" never guessed
- [x] Agent 2: proxies in 08_Proxy_Media, reused, originals untouched
- [x] Agent 3: focus, exposure, black frames, shake, motion and near-duplicates measured with OpenCV; keep / check / reject with reasons
- [x] The made-up best-shot score replaced; the editing plan leaves out rejected clips and duplicates and says why
- [x] Shots page with Good / Bad labels (history kept) and the agreement report, per project and across projects
- [x] Migration 0010; full suite on SQLite and PostgreSQL; browser test as owner, editor and viewer, on desktop and phone
- [ ] Agreement with your judgement on ~100 of your own shots: NOT VERIFIED (needs your labels)
- [ ] Real camera files: NOT VERIFIED (FFmpeg-tagged test clips only)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 7 items

- [x] A-roll by speech found in the sound (measured rule, reason shown); B-roll; missing shots per section
- [x] Main edit: A-roll on V1, cutaways on V2, camera sound on A1, dissolves where there is media; multi-camera by recording time
- [x] Highlight (about 2 minutes, says when footage is short) and short (9:16 centre crop, up to 60 s)
- [x] Versioned timelines (main, highlight, short) in Resolve; earlier versions never replaced
- [x] Your changes per clip (role, section, part to use), kept as history, applied on every rerun; owner-only rerun
- [x] Agent 5: white balance and exposure per clip, grouped by camera and matched to the A-roll camera, checked on the frames
- [x] Agent 6: four looks and a creative LUT; node plan 1-2-3; a missing node is a manual step
- [x] Highlight and short rendered and checked with the main edit; all wait at your final render approval
- [x] Compare two edit versions (added, removed, trimmed, moved, roles, lengths) and grades
- [x] Migration 0011; full suite on SQLite and PostgreSQL; browser test as owner, editor and viewer, on desktop and phone
- [ ] The Sendai sample: NOT VERIFIED (footage not available to me)
- [ ] Real DaVinci Resolve (multi-track import, dissolves, timeline size, nodes 2–3): NOT VERIFIED (stand-in only)
- [ ] The speech rule and the grade on your own recordings: NOT VERIFIED
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Decisions needed from you

1. Is there real data in the Docker database? If yes, may I back it up (with the new `scripts.backup` command) before Docker is touched?
2. The GitHub repository is public, but the README says "Proprietary". Should it be private?
3. GitHub CI cannot run until the account's billing lock is cleared.
4. Please run the Resolve probe on the Mac mini and send me its report (steps in phase-04/REPORT.md). (Phase 4)
5. Is there a document 001? Only 002, 003 and 004 were provided.
6. Which AI provider, which model, and what monthly limit? (Phase 5 is built and runs free on built-in rules until then; paid, so not chosen without you)
7. Which photo software? (Phase 10)
8. Where should backup copies be kept (external drive, NAS, a cloud service)? (Phase 3; nothing is sent anywhere until you choose)
9. About 100 of your own shots, each labelled good or bad on the project's Shots page, to test Agent 3's shot check against your judgement. (Phase 6 is built; the page is ready)
10. The Sendai sample footage, to run Phase 7's own test (edit and grade it, change it, rerun). (Phase 7)
