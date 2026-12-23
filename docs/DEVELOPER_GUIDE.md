# Developer guide

How the code is laid out, how to run and test it, and the rules of this project. For deployment see
[DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md). For the system's history and audits see `docs/phases/`.

## Setup

```bash
cd backend
python -m venv .venv && .venv/Scripts/activate      # macOS: source .venv/bin/activate
pip install -e ".[test]" -c constraints.txt          # pinned versions
cp ../.env.example ../.env                           # then fill in the secrets
alembic upgrade head                                 # PostgreSQL; SQLite tables are made at start-up
uvicorn app.main:app --port 8000                     # the API
python -m scripts.worker_loop                        # a worker (one or more)
python -m app.workflow.reaper                        # the reaper (gives back steps of dead workers)

cd ../frontend && npm ci && npm run dev              # the dashboard on :3000
```

You need **ffmpeg** on the PATH. Optional:
- the YuNet face model (`PHOTO_FACE_MODEL`);
- faster-whisper (`pip install -e ".[transcription]"`).

## Layout

| Folder | What is in it |
|---|---|
| `backend/app/workflow/` | The engine. `stages.py` (video steps 1–24, photo steps 101–112, `STAGE_AGENTS`, `STAGE_DEPENDENCIES`, `APPROVAL_GATES`, `pipeline_stages()`); `machine.py` (states, advance, start/retry); `modes.py` (AUTO/MANUAL/HYBRID/CUSTOM, `CREATIVE_GATES`, `OWNER_ONLY_GATES`); `execution.py` (runs one step, `_run_stage`); `reaper.py` (dead workers, interrupted renders). |
| `backend/app/agents/` | The agents. `base.py` (`BaseAgent.run`: input check, output, validation); `aNN_real.py`, `photo_agents.py`; `synthetic.py` (`get_agent`, the registry); `catalog.py` (names, modes, permissions); `validator.py` (source-of-truth rules). |
| `backend/app/routers/` | The HTTP API, one file per area. Every route needs sign-in except `/health`, login/logout and the signed `/media/preview` link (`test_phase12` checks every route). |
| `backend/app/render/`, `resolve/`, `photo/` | Rendering (local ffmpeg and Resolve), the Resolve controller client, the photo engines. |
| `backend/app/ops/` | Operations: `backups.py` (backup and restore, with files), `storage.py` (storage report), `benchmark.py`, `disk.py` (full disk and no memory, said plainly). |
| `backend/scripts/` | Commands: `worker_loop`, `backup`, `restore`, `storage_report`, `benchmark`, `run_integration` (drives a running stack as the owner), `seed`. |
| `backend/alembic/versions/` | Database migrations (head: `0014_photo_pipeline`). |
| `resolve_controller/` | Runs next to DaVinci Resolve. It takes commands from the backend and runs them through Resolve's scripting API. |
| `frontend/` | The Next.js dashboard (`app/` pages, `lib/api.ts`). |

## Adding an agent or a step

1. Write the agent: a class based on `BaseAgent` with `AGENT_ID` and `produce_output()`. Every measured value carries
   its `source`; the validator refuses invented measurements.
2. Register it in `agents/synthetic.py` (`SYNTHETIC_AGENTS`) and describe it in `agents/catalog.py`.
3. A new step: add it to `WorkflowStage`, `STAGE_AGENTS`, `STAGE_DEPENDENCIES` and the right `pipeline_stages`. If
   people decide it, add a gate to `APPROVAL_GATES`, and to `CREATIVE_GATES` or `OWNER_ONLY_GATES`.
4. New columns need an Alembic migration. Never edit a released migration.
5. Tests: the agent's output, its gate in every mode, and a full project still finishing
   (`test_phase11_integration.py`).

## Tests

```bash
cd backend
pytest -m "not postgres" -q                       # SQLite, about 12 minutes
# PostgreSQL (as CI does): a fresh database, migrated
export DATABASE_URL=postgresql+psycopg://user@host:5432/davance_test TEST_DATABASE_URL=$DATABASE_URL
alembic upgrade head && pytest -q                 # needs pg_dump/pg_restore on the PATH
ruff check app ../resolve_controller scripts
cd ../frontend && npm run lint && npm run type-check
```

- Never run two SQLite test runs at once: they share `./test_davance.db`.
- On a machine short of memory, set `OPENBLAS_NUM_THREADS=1` and `FFMPEG_THREADS=2`.
- The full-studio tests are `test_phase11_integration.py` (every mode, both projects) and `test_phase11_failures.py`
  (power, network, disk, Resolve, costs).

## The rules of this project

- **The owner stays in control.** The final render, publishing, the package and the final photo approval are never
  automatic, in any mode. Test approvals happen only in throwaway databases.
- **Originals are only read.** Exports never overwrite; a new attempt makes a new version or a new folder.
- **Measured, not guessed.** A value that could not be measured is "not measured" with the reason. It is never a
  made-up number.
- **No paid service, purchase or major architecture change without the owner's yes.**
- **Small steps.** Preserve what works. One branch per phase. Tests and evidence before "done".
- **Public repository.** No secrets, private paths, personal data or the owner's media in commits.
