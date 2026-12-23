# Maintenance schedule

What keeps the studio safe and fast, how often, and the command for each. Commands run from `backend/` with the
production `.env` loaded. None of them deletes anything.

## Daily

| What | How | Look for |
|---|---|---|
| Backup of the database | `python -m scripts.backup --out /backups` | "backup written to …"; `media: missing 0` |
| Glance at the dashboard | Errors page, Approvals page | Stopped steps waiting for you; their reason says what to do |

## Weekly

| What | How | Look for |
|---|---|---|
| Full backup with the project files | Stop the workers, `python -m scripts.backup --out /backups --with-media`, start them again | "registered but not found: 0" |
| Copy the backups off the machine | To the place you choose (decision 8 in the checklist) | The newest folder is there and the same size |
| Storage report | `python -m scripts.storage_report` | Free space above 20 %. "Could be cleaned" lists finished projects' proxies and failed renders: delete them yourself if you agree. |
| Free memory | Activity Monitor (Mac) / Task Manager | At least 4 GB free at rest; otherwise set `FFMPEG_THREADS=2` |

## Monthly

| What | How | Look for |
|---|---|---|
| Restore drill | `python -m scripts.restore <newest backup> --target-url <a new database> --media-to <a new empty folder>` | `"ok": true`, `old_paths_left: 0`, no missing files. Then drop the drill database and folder. |
| Python dependency audit | `pip install pip-audit` once, then `pip-audit -r constraints.txt --no-deps --disable-pip` | No known vulnerability. If one appears, check whether the app uses the affected part (see the Phase 12 security review). |
| Frontend dependency audit | `cd frontend && npm audit --omit=dev --registry=https://registry.npmjs.org` | "found 0 vulnerabilities" |
| Spending | Costs page | Below the monthly limit (`AI_MONTHLY_LIMIT_USD`) |

## Before and after an update

1. A full backup with `--with-media`, and a restore drill from it.
2. `alembic upgrade head` on a **copy** first (restore the backup into a new database, migrate that), then on the
   real database.
3. Run the tests (`pytest`) on the new version, and the benchmark (`python -m scripts.benchmark`). Compare with the
   last benchmark report: slower by more than 20 % needs a look.
4. DaVinci Resolve updates: run the Resolve probe again (`docs/phases/phase-04/REPORT.md`) before using the new version
   for a delivery.

## Every few months, or when something feels slow

- `python -m scripts.benchmark --production-machine "Mac mini" --database-url <the real database>`. It compares the
  machine with the targets (render, proxies, photos, memory, disk). It also shows how long each step really takes.
  **Buy hardware only when it says a target is not met and a setting cannot fix it.**
- Rotate the secrets (`JWT_SECRET`, `CONTROLLER_SERVICE_TOKEN`) if anyone who had them leaves. Everyone signs in
  again; the Resolve controller and the publisher need the new token.

## Logs

The backend, worker and reaper log to standard output. Under Docker, keep the logs bounded: the `json-file` driver
with `max-size: 10m` and `max-file: 5` for each service. Logs never contain passwords or tokens.

## Watch list

| Item | Since | Why |
|---|---|---|
| Pillow 13.0.0, GHSA-rr9w-vmjp-9cg9 (ImageMath integer divide) | 2026-12-23 | No fixed release yet. The app never uses ImageMath, so it is not exposed. Update Pillow when a fix is out. |
