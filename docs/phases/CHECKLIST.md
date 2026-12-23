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
| 8 Agents 7–9 | `phase/08-agents-7-9` | **Acceptance passed on test clips against the Resolve stand-in** (listening by ear, the Sendai sample, real Resolve, paid AI voice, real translation, Docker, CI not verified) | [phase-08/REPORT.md](phase-08/REPORT.md) |
| 9 Agents 10–12 | `phase/09-agents-10-12` | **Acceptance passed on test clips** (keyword search volumes, analytics, real AI wording, real platform upload, Docker, CI not verified) | [phase-09/REPORT.md](phase-09/REPORT.md) |
| 10 Photo agents 13–18 | `phase/10-photo-agents` | **Acceptance passed on generated photos against the Resolve stand-in**; your 16 photos run locally, unchanged (real Resolve, RAW, faces, Docker, CI not verified) | [phase-10/REPORT.md](phase-10/REPORT.md) |
| 11 Integration | `phase/11-integration` | **Acceptance passed**: documentary and photo project from brief to approved delivery in all four modes, alone and together, through power, network, disk and Resolve failures (stand-in documentary, stand-in Resolve, priced stand-in provider) | [phase-11/REPORT.md](phase-11/REPORT.md) |
| 12 Optimization and deployment | `phase/12-optimization-deployment` | **Phase tests passed**: benchmark on this PC, security review, full restore on a clean folder; final acceptance (blueprint Part 9): 13 of 17 met, the rest wait for the Mac mini, the Sendai sample, an AI provider and your sign-off | [phase-12/REPORT.md](phase-12/REPORT.md) |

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

## Phase 8 items

- [x] Adaptive noise reduction per clip (none for a clean recording, refused if it harms the voice); loudness within 1 LU
- [x] Music by mood or your choice, ambient sound in pauses, effects at section changes: only from cleared files
- [x] A mix of each cut (stems + mix) at the target loudness, true peak ≤ −1 dBTP; the render uses it
- [x] Narration: your recording placed in a pause, or a free draft voice; the paid AI voice refused, nothing sent
- [x] Transcripts (you, a file beside the clip, or faster-whisper when installed); subtitles through the cut with broadcast rules
- [x] Subtitle timing checked against the finished voice track; SRT and WebVTT downloads; burned into the cuts you choose
- [x] Translation through the AI adapter (mock marked as not real); pronunciation list with where each word is heard
- [x] Title, name captions, place cards, end card with licence credits: safe area, contrast ≥ 4.5:1, in the render
- [x] Graphics track and stem tracks in Resolve (stand-in), camera sound switched off; SRT import as a manual step
- [x] Thumbnails from real frames of the render, away from graphics, contrast-checked, ≤ 2 MB
- [x] Finish page with your choices and owner-only reruns; migration 0012; full suite on SQLite and PostgreSQL; browser as owner, editor and viewer, desktop and phone
- [ ] Listening by ear: NOT VERIFIED (yours to do on the Finish page)
- [ ] The Sendai sample: NOT VERIFIED (footage not available to me)
- [ ] Real DaVinci Resolve (graphics track, stems, SRT import): NOT VERIFIED (stand-in only)
- [ ] Paid AI voice: NOT VERIFIED (not set up; needs your approval)
- [x] faster-whisper (after your approval): your words timed by speech recognition, only on clips with speech; subtitle timing PASS on all three cuts
- [ ] A real translation provider: NOT VERIFIED (not chosen)
- [ ] An animated map: NOT VERIFIED (needs your Fusion template)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 9 items

- [x] Agent 10: titles, description, tags and hashtags from the project itself, each saying where it came from; the template titles are gone
- [x] Keywords from the project's own words with where they were found; search volume "unknown", never invented
- [x] Chapters from the edit's sections at their real times, checked against YouTube's rules; none (with the reason) when the cut is too short
- [x] Research credits under "Sources:" on every description, your own included
- [x] Agent 11: hook, where viewers may leave, highlights and short-video ideas, every item marked as an estimate; performance and engagement "not available"
- [x] Agent 12: your changes kept and used on every run; revision (owner) makes a new version; compare two versions; approve or reject the package, then publishing
- [x] Nothing leaves before approval: delivery zip, "delivered", the publisher queue and the final render download are behind the approvals
- [x] Migration 0013; full suite on SQLite and PostgreSQL; browser test as owner, editor and viewer, on desktop and phone
- [ ] Keyword search volumes: NOT VERIFIED (no keyword tool; your decision)
- [ ] Performance and engagement from real viewers: NOT VERIFIED (no analytics account; your decision)
- [ ] Real AI wording for titles and descriptions: NOT VERIFIED (mock only; decision 6)
- [ ] Upload to YouTube, Facebook or Instagram: NOT VERIFIED (no platform account; nothing was uploaded)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 10 items

- [x] A photo pipeline (steps 101–112) in the same workflow engine, with every mode and control; the video steps unchanged
- [x] Agent 13: fingerprints, metadata, measurements (sharpness, exposure, white balance, noise, duplicates), a plan per photo
- [x] Agent 15: measured exposure and white balance, series matched, looks and crops; Agent 14: natural retouching with a texture check
- [x] Agent 16: background and marked areas, as separate layers joined by a Fusion composition; Agent 17: designs in your formats with your text
- [x] Agent 18: export only what was approved, never overwriting; QC including "originals unchanged"
- [x] Photos page: your choices, three owner decisions with revision and reject; exports locked and the ZIP only after the final approval; the final approval never automatic
- [x] Resolve commands (album, versions, CDL, crop, look, Face Refinement, Fusion, photo render) tested against the strict stand-in
- [x] Migration 0014; full suite on SQLite and PostgreSQL; browser test as owner, editor and viewer, on desktop and phone
- [x] Your 16 photos run through every step on this PC: 32/32 QC pass, 16/16 originals unchanged (nothing of them committed)
- [ ] The real Resolve photo API: NOT VERIFIED (the free edition refuses outside scripts; Studio on the Mac mini)
- [ ] RAW: NOT VERIFIED (no RAW files yet)
- [x] Faces found automatically on this PC with the free YuNet model (approved): 15 of your 16 photos, retouched, QC 32/32 (Mac mini and Docker still need the model)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 11 items

- [x] Documentary (stand-in) from brief to approved delivery in AUTO, MANUAL, HYBRID and CUSTOM; every step, result and gate checked
- [x] Photo project from intake to the delivery ZIP in all four modes
- [x] Both projects at once in one studio, two workers, nothing mixed between them
- [x] Power: a worker dies in the middle of a step (tests, and killed for real on the running stack); the step finishes once
- [x] Found and fixed: a power cut during a render blocked the project for good; the reaper now closes the cut-off render and the retry makes a new version
- [x] Network: both projects finish with every outside connection refused; nothing tried to connect
- [x] Disk full in the middle of an export: plain message, no automatic retry into the same full disk, nothing delivered, Try again finishes it
- [x] Resolve closes in the middle of an export (stand-in): stopped with the reason; found and fixed: Try again now exports into a new folder
- [x] Cost totals: the priced stand-in provider's invoice, the ledger, the Cost page and the dashboard agree to the cent
- [x] Optional `FFMPEG_THREADS` for machines short of memory (unset: unchanged)
- [x] Full suite on SQLite and PostgreSQL
- [ ] The real Sendai sample: NOT VERIFIED (not received; decision 10)
- [ ] Real provider bills: NOT VERIFIED (no paid provider; decision 6)
- [ ] Real Resolve closing: NOT VERIFIED (free edition refuses scripts; Mac mini)
- [ ] A live power cut during the photo export: NOT CAUGHT (the export finished in the same second as the cut; covered by the test)
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Phase 12 items

- [x] Benchmark command (render, proxy, photo, disk, database, step times, AI spending); run on this PC; no hardware advice from a PC that is not the Mac mini
- [x] Memory: in-place colour and save, 24 MP photo peak about 1,190 to about 740 MB, pictures identical; "out of memory" said plainly and waits for you
- [x] Storage report: sizes, largest files, free space, what could be cleaned with the reason; never deletes
- [x] Security review: every route checked without credentials; machine token checked first and in constant time (fixed); production refuses open CORS and insecure cookies; pip-audit and npm audit
- [x] Backup with the project files, restore into a new database and a new empty folder; full drill with the app started on the restored copy
- [x] User guide, developer guide, maintenance schedule; deployment guide updated
- [ ] The benchmark on the Mac mini, with the targets: NOT RUN (the Mac mini; decision 4)
- [ ] Final acceptance (blueprint Part 9): 13 of 17 met; real Resolve, real AI, the Sendai sample, and your sign-off are open
- [ ] Docker stack started with the changes: NOT VERIFIED (database not backed up yet)
- [ ] GitHub CI run: NOT VERIFIED (billing lock)

## Decisions needed from you

1. Is there real data in the Docker database? If yes, may I back it up (with the new `scripts.backup` command) before Docker is touched?
2. The GitHub repository is public, but the README says "Proprietary". Should it be private?
3. GitHub CI cannot run until the account's billing lock is cleared.
4. Please run the Resolve probe on the Mac mini and send me its report (steps in phase-04/REPORT.md). (Phase 4; since Phase 10 also with `--test-photo <a photo>`)
5. Is there a document 001? Only 002, 003 and 004 were provided.
6. Which AI provider, which model, and what monthly limit? (Phase 5 is built and runs free on built-in rules until then; paid, so not chosen without you)
7. ~~Which photo software?~~ DaVinci Resolve (2026-12-23). (Phase 10)
8. Where should backup copies be kept (external drive, NAS, a cloud service)? (Phase 3; nothing is sent anywhere until you choose)
9. About 100 of your own shots, each labelled good or bad on the project's Shots page, to test Agent 3's shot check against your judgement. (Phase 6 is built; the page is ready)
10. The Sendai sample footage, to run Phase 7's own test (edit and grade it, change it, rerun). (Phase 7)
11. Listen to the three mixes on the Finish page and say whether the music level, the dip and the cleaning are right. (Phase 8)
12. A paid AI voice (for example ElevenLabs): yes or no, and a monthly limit. Until then your own recording or the free draft voice is used. (Phase 8)
13. ~~May I install faster-whisper?~~ Yes (2026-12-23); installed and verified, see the Phase 8 addendum.
14. A keyword tool for search volumes (paid): yes or no. Until then volume is shown as unknown. (Phase 9)
15. An analytics connection (for example YouTube Analytics, which needs access to your channel) for performance and engagement: yes or no. (Phase 9)
16. A few RAW files from each of your cameras, for the RAW check. (Phase 10)
17. ~~May I download the free YuNet face model?~~ Approved and installed on this PC; set `PHOTO_FACE_MODEL` on the Mac mini too. (Phase 10)
18. Your sign-off on the final acceptance (blueprint Part 9), once the open criteria are closed. (Phase 12)
19. The benchmark targets in phase-12/REPORT.md are assumptions: change any you disagree with before the Mac mini run. (Phase 12)
