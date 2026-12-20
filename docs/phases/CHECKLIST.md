# Phase checklist

One branch per phase, `phase/NN-name`. A phase is marked done only when its acceptance test passed;
anything that could not be tested is listed as NOT VERIFIED in that phase's report.

| Phase | Branch | Status | Report |
|---|---|---|---|
| 0 Audit, plan, backup | — | Done, approved | audit report (outside the repository) |
| 1 Core foundation | `phase/01-core-foundation` | **Acceptance passed** (Resolve, real AI, Docker, CI not verified) | [phase-01/REPORT.md](phase-01/REPORT.md) |
| 2 Dashboard | `phase/02-dashboard` | Next | |
| 3 Shared infrastructure | | Not started | |
| 4 DaVinci Resolve | | Not started; needs the Mac mini | |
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

## Decisions needed from you

1. Is there real data in the Docker database? If yes, may I back it up before Docker is touched?
2. The GitHub repository is public, but the README says "Proprietary". Should it be private?
3. GitHub CI cannot run until the account's billing lock is cleared.
4. Which DaVinci Resolve version runs on the Mac mini / Studio? (Phase 4)
5. Is there a document 001? Only 002, 003 and 004 were provided.
6. Which AI provider, and what monthly budget? (Phase 5; paid, so not chosen without you)
7. Which photo software? (Phase 10)
