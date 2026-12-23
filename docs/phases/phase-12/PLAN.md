# Phase 12: optimization and deployment — plan

From the approved plan: *fast, secure and maintainable on the Mac mini.* Depends on Phase 11.
"Do not buy new hardware until the Phase 12 benchmark."

| Approved item | How it is done here |
|---|---|
| Benchmark before any hardware advice | `scripts/benchmark.py`: one command that measures this machine. It measures render speed (seconds of 1080p video per second), photo speed (seconds per photo for the colour step and the export), database speed, disk write and read speed, free memory and disk, and the step times of the projects already in the database. It writes a JSON file and a readable report. It gives **no** hardware advice from a PC that is not the Mac mini: the advice section is filled only from a run on the Mac mini (or another named target), against targets written down in advance. |
| Memory, storage, proxy and API cost tuning | <ul><li>**Memory**: "out of memory" gets a plain message and the same treatment as "disk full" (stop, explain, Try again), instead of a raw error. `FFMPEG_THREADS` (Phase 11) is measured by the benchmark.</li><li>**Storage**: `scripts/storage_report.py` shows each project's size by folder (proxies, exports, cache...), the largest files and the free space, and lists what *could* be cleaned (with the reason). It never deletes anything.</li><li>**Proxy**: the benchmark measures proxy creation speed, to choose the proxy setting on the Mac mini.</li><li>**API cost**: the existing ledger and monthly limit are checked by the benchmark report (spent, calls, cost per project). No paid provider is chosen (decision 6).</li></ul> |
| Security and recovery tests | <ul><li>**Security review**: dependency audits with the free tools `pip-audit` and `npm audit`. A test that every API route needs sign-in except a short, written list. A check of the production settings guard (secrets, cookies, CORS). Upload and path checks. Written up in `SECURITY_REVIEW.md`; what is found is fixed or listed.</li><li>**Recovery**: backup can include the project files (`--with-media`). Restore can put them in a **new, clean folder** (`--media-to`), with every stored path pointed at the new place and every file checked against its checksum.</li></ul> |
| User and developer guides | `docs/USER_GUIDE.md` (for you: projects, modes, approvals, photos, what to do when a step stops). `docs/DEVELOPER_GUIDE.md` (setup, layout, how to add an agent or a step, tests, migrations, the rules of this project). |
| Maintenance schedule | `docs/MAINTENANCE.md`: what to do daily, weekly, monthly and before an update (backups and a restore drill, the storage report, dependency audits, log rotation, model files, Resolve updates), each with the command. |

**Test:**
1. The benchmark report from this PC.
2. The security review.
3. **A full restore on a clean folder:** back up the Phase 11 live database with its files, restore both into a new
   database and a new, empty folder, start the app on the restored copy, and check through the API that the projects,
   approvals and files are all there and unchanged.

**Acceptance:** "All final criteria in blueprint Part 9 are met and you sign off." Part 9 of the Master System
Blueprint lists 17 final criteria. The report checks each one against its evidence. **Your sign-off is yours to
give**; it stays open until you give it.
