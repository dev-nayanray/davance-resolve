# Phase 12: optimization and deployment. Work report

Branch `phase/12-optimization-deployment`, starting from `052e653` (Phase 11). Date: 2026-12-23. Plan: [PLAN.md](PLAN.md).

Status: **the three Phase 12 tests passed.**
1. The benchmark report from this PC.
2. The security review.
3. A full restore on a clean folder, with the app started on the restored copy.

**The final acceptance (blueprint Part 9) is not complete.** 13 of its 17 criteria are met. Four need the Mac mini or
something only you can give: real Resolve, the Sendai sample, a real AI provider. Then **your sign-off**, which is
yours alone. See "Final acceptance" below.

No paid service was used, nothing was bought, nothing was published, and Docker was not touched.

## What Phase 12 had to deliver

| Plan item | Result |
|---|---|
| Benchmark before any hardware advice | Done. `python -m scripts.benchmark` measures:<ul><li>render and proxy speed;</li><li>photo speed;</li><li>disk and database speed;</li><li>free memory and disk;</li><li>how long each step really took, and the AI spending.</li></ul>A measurement that fails is reported as failed, never guessed. **No hardware advice was given**: it is given only for a run on the production machine (`--production-machine "Mac mini"`), against targets written down in advance (below). |
| Memory tuning | Done.<ul><li>The photo colour step and the file writer now work in place. For a 24 MP photo, peak memory fell from **about 1,190 MB to about 740 MB (−38 %)**, and the export got faster (2.0 → 1.3–1.4 s). The pictures are **bit-for-bit identical**, proved by two tests against the old formulas.</li><li>"Out of memory" now gets a plain message and waits for you ("Close other programs … then press Try again"), as "disk full" does since Phase 11. This covers Python, Windows ("paging file is too small") and ffmpeg.</li><li>`FFMPEG_THREADS` (Phase 11) was measured: with 2 threads, a 1080p render needs **202 MB instead of 453 MB**, at 10.9× instead of 15.7× real time.</li></ul> |
| Storage tuning | Done. `python -m scripts.storage_report` shows:<ul><li>each project's size by folder, and its largest files;</li><li>the free space;</li><li>what *could* be cleaned, with the reason: the proxies of finished video projects, and renders that failed and were never delivered.</li></ul>**It never deletes anything.** Photo previews are not suggested, because the Photos page uses them. |
| Proxy tuning | Measured: a 720p proxy is made at 12.4× real time on this PC. No change is needed here; the Mac mini run decides its setting. |
| API cost tuning | The benchmark reports the AI calls and their cost from the ledger. Nothing to tune until a provider is chosen (decision 6). The Phase 11 cost check (invoice = ledger = Cost page) still passes. |
| Security tests | Done, see [SECURITY_REVIEW.md](SECURITY_REVIEW.md).<ul><li>All 103 API operations were called with no credentials: 98 refuse, and 5 are public on purpose.</li><li>**Fixed:** the machine endpoints read the request body before checking the token; now the token is checked first, in constant time.</li><li>**Added:** production refuses `*` in CORS and insecure cookies.</li><li>`pip-audit`: one Pillow advisory, which the app does not touch (no fix released yet; on the watch list).</li><li>`npm audit`: 0.</li><li>No secrets or private details in the repository.</li></ul> |
| Recovery tests | Done. `scripts.backup --with-media` copies every project folder, each file with its checksum. `scripts.restore --media-to` puts them in a new, empty folder, points every stored path at it, and checks every file. The full drill is below. |
| User and developer guides | [docs/USER_GUIDE.md](../../USER_GUIDE.md), [docs/DEVELOPER_GUIDE.md](../../DEVELOPER_GUIDE.md); DEPLOYMENT_GUIDE §7 updated. |
| Maintenance schedule | [docs/MAINTENANCE.md](../../MAINTENANCE.md): daily, weekly, monthly, before an update, and a watch list, each with its command. |

## Test 1: the benchmark on this PC

[logs/benchmark_this_pc.md](logs/benchmark_this_pc.md) (and `.json`). The PC: AMD, 8 cores and 16 threads, 16.2 GB
of memory (3.5 GB free at the start), 10.5 % of the disk free. All media used was generated.

| Measurement | Result | Peak memory |
|---|---|---|
| Render 1080p, ffmpeg's threads | 15.7× real time | 453 MB |
| Render 1080p, 2 threads | 10.9× real time | 202 MB |
| Render 1080p, quality preset (medium) | 6.3× real time | 1,063 MB |
| Proxy, 720p | 12.4× real time | 502 MB |
| Photo export, 24 MP | 1.29 s per photo | 962 MB (3 photos) |
| Disk write | 1,041 MB/s | — |
| Database query | 0.10 ms median | — |

**This is not the production machine, so it says nothing about the Mac mini, and no hardware advice was given.**
The targets for the Mac mini run are **assumptions for you to change**:

| Target | Value | Why |
|---|---|---|
| Render | ≥ 1× real time | a 10-minute film renders in 10 minutes or less |
| Proxy | ≥ 2× real time | an hour of footage gets its proxies in 30 minutes |
| Photo | ≤ 5 s per 24 MP photo | a 200-photo shoot exports in under 17 minutes |
| Free memory | ≥ 4 GB | room for a render, the photo engine and the app |
| Free disk | ≥ 20 % | room for a shoot plus its exports and backups |
| Disk write | ≥ 200 MB/s | copying a card and writing renders without waiting |

Two things to know:
- The production render is done by **Resolve**. This benchmark measures the local ffmpeg path, so Resolve's own
  render speed is measured by the Resolve probe on the Mac mini.
- **This PC fails one target already:** 10.5 % free disk is below 20 %.

## Test 2: the security review

[SECURITY_REVIEW.md](SECURITY_REVIEW.md), with [logs/pip_audit.txt](logs/pip_audit.txt) and
[logs/npm_audit.txt](logs/npm_audit.txt).

## Test 3: a full restore on a clean folder

The drill script is `drill12.py`, in the scratch folder. Log: [logs/restore_drill.log](logs/restore_drill.log);
result: [logs/restore_drill.json](logs/restore_drill.json).

The source was a copy of the Phase 11 live database, cut down to the two finished run-4 projects (the documentary
and the photos), with all users and settings. The full live database has 69 test projects with 8.7 GB of files.
Copying them twice would have taken 17 GB of this PC's 44 GB free.

1. **A clean copy of the code** (565 files: what a commit holds, no database, no media) in a new folder.
2. **Backup with files**: 3,625 rows in 23 tables, 71 files (92.8 MB).
3. **Restore into a new database and a new, empty folder.** All rows and the schema (`0014_photo_pipeline`) match.
   The 7 registered files are all there, with their checksums. 52 stored paths were pointed at the new folder; **0
   old paths are left**.
4. **The original project folders were moved away**, as if the old machine were gone.
5. **The app was started from the clean copy on the restored database**, and the owner was checked through the API:
   - **Photos**: COMPLETED, 12 of 12 steps, 3 approvals. **The delivery ZIP downloads, and its checksum matches the
     backup.**
   - **Documentary**: COMPLETED, 24 of 24 steps, 7 approvals. **Both renders download, and their checksums match.**
6. The original folders were put back, and every process the drill started was stopped.

**DRILL PASSED.** The same path is tested in `test_phase12.py` on every run:
`test_a_finished_project_restores_with_its_files_into_a_clean_folder`.

The first attempt of the drill hung on my own mistake: the script waited for the file copy before giving it the file
list. It was stopped and fixed, and the originals were never touched.

## Tests

`backend/app/tests/test_phase12.py`, 16 tests:
- the restore with files, and its refusals;
- path moving in every spelling;
- out of memory, everywhere it appears;
- the storage report (and that it deletes nothing);
- the identical colour and save results;
- every route without credentials;
- the machine token checked first;
- forged preview links;
- the production guard;
- the benchmark advice.

Full suite:

| Database | Result | Log |
|---|---|---|
| SQLite | **755 passed, 1 skipped, 0 failed** (11 min) | [logs/full_sqlite.log](logs/full_sqlite.log) |
| PostgreSQL 16 | **764 passed, 1 skipped, 0 failed** (14 min; the first run found that the new restore test always restored into SQLite, which a PostgreSQL backup rightly refuses; the test now restores into a new PostgreSQL database and drops it) | [logs/full_pg.log](logs/full_pg.log) |

Ruff: all checks passed.

## Final acceptance: blueprint Part 9

From the Master System Blueprint (document 004), Part 9, "Final acceptance criteria". DAVANCE RESOLVE AI may be called
complete only when all of these hold. Here is each one, with the evidence.

| # | Criterion | State | Evidence |
|---|---|---|---|
| 1 | Each of the 18 main agents really works | **Partly**: all 18 run, are tested, and do their job with measured data and built-in rules. Where wording needs a real AI model (titles, descriptions, translation, voice), it runs in mock mode until you choose a provider (decision 6). | Phases 6–10 reports |
| 2 | Each agent's responsibility and output can be checked | Met. Every output is stored, validated, and carries the source of each value; nothing is invented. | Phases 5–10; `validator.py` |
| 3 | Shared system components work | Met: the manual-work lock, version compare, library, licence registry, LUTs, camera profiles, backups. | Phase 3 |
| 4 | Data flows from research to production | Met: research feeds the plan, the edit and the SEO credits, through to delivery. | Phases 5, 9, 11 |
| 5 | DaVinci Resolve integration tested | **NOT MET**: tested only against a strict stand-in. The free Resolve on this PC refuses outside scripts; this needs Resolve Studio on the Mac mini (decision 4). | Phases 4, 7, 10 |
| 6 | Photo engine integration tested | **Partly**: the local engine is fully tested, also with your 16 photos. The Resolve photo engine is tested only against the stand-in (as 5). | Phase 10 |
| 7 | Non-destructive editing works | Met: originals fingerprinted and unchanged, versions never overwritten, a cut-off attempt gets a new version or folder. | Phases 3, 10, 11 |
| 8 | Manual override works | Met: the four modes, the per-agent modes, the manual-work lock, start, Try again, start again from a step. | Phases 1, 3, 11 |
| 9 | Backup and recovery tested | Met: checked backup and restore (Phase 3), and a full restore on a clean folder with the files (this phase). Where the copies are kept is your decision 8. | This report |
| 10 | Version history works | Met: versions of plans, edits, grades, mixes, packages, photos, with compare. | Phases 3, 7–10 |
| 11 | Copyright and source tracking works | Met: the licence registry, the rights gates (a file without a cleared licence blocks the render), research credits on every description. | Phases 3, 5, 8, 9 |
| 12 | Mobile dashboard works | Met **in a phone-sized browser** (390 px), as owner, editor and viewer. Not tried on a real phone. | Phases 2, 9, 10 |
| 13 | QC and approval system works | Met: QC before and after the render, photo QC, every gate, revision and reject. | Phases 4, 7–11 |
| 14 | Full documentary end-to-end test passes | **Partly**: passes with the stand-in documentary in all four modes and through failures (Phase 11). The Sendai sample has not arrived (decision 10). | Phase 11 |
| 15 | Photo production end-to-end test passes | Met: generated photos in every mode (Phase 11), and your 16 photos locally (Phase 10). | Phases 10, 11 |
| 16 | The final export is made correctly | **Partly**: local renders and exports pass QC and their checksums. Resolve's own render is NOT VERIFIED (as 5). | Phases 7, 10, 11 |
| 17 | Nothing is published without the owner's permission | Met: publishing, the package and the final approvals are owner-only and never automatic in any mode. Nothing was ever published. | Phases 9, 11 |

**13 met, 4 not (5 not met; 1, 6, 14 and 16 partly).** What closes them is in your hands, not in code:
1. the Resolve probe with Resolve Studio on the Mac mini (decision 4);
2. the Sendai sample (decision 10);
3. an AI provider and a monthly limit (decision 6).

Then the benchmark on the Mac mini (`--production-machine "Mac mini"`), and **your sign-off**.

## Changed files

- New:
  - `backend/app/ops/benchmark.py`, `backend/app/ops/storage.py`, `backend/app/auth/service_token.py`;
  - `backend/scripts/benchmark.py`, `backend/scripts/storage_report.py`;
  - `backend/app/tests/test_phase12.py`.
- Changed:
  - `backend/app/ops/backups.py`, `backend/scripts/backup.py`, `backend/scripts/restore.py`: files in backups, restore
    to a new folder;
  - `backend/app/ops/disk.py`, `backend/app/agents/base.py`, `backend/app/workflow/execution.py`: out of memory;
  - `backend/app/photo/recipe.py`, `backend/app/photo/engine.py`: in-place colour and save;
  - `backend/app/routers/misc.py`, `backend/app/routers/publishing.py`, `backend/app/config.py`: security.
- Docs: `docs/USER_GUIDE.md`, `docs/DEVELOPER_GUIDE.md`, `docs/MAINTENANCE.md`, `docs/DEPLOYMENT_GUIDE.md` (§7),
  `docs/phases/phase-12/`, `docs/phases/CHECKLIST.md`.
