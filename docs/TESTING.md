# TESTING

**Phase 2 — test suite and strategy**

## Test layers

### Unit tests (pytest)
Located in `backend/app/tests/`. Use an in-memory SQLite database (no
Docker required) + the real workflow engine. Run with:

```bash
cd backend
pip install -e ".[test]"
pytest -q
```

Current Phase 2 test files:
- `test_workflow.py` — the deterministic state machine: advance, dependency
  enforcement, approval gates, SUPERSEDED cascade, idempotency, retries, the
  reaper, audit events.
- `test_auth.py` — JWT, argon2 password hashing, RBAC (viewer cannot approve,
  editor can create, owner can approve).
- `test_agents.py` — the 11 synthetic agents produce schema-valid outputs;
  the source-of-truth validator rejects `source='unknown'` on measured fields
  and accepts it on creative fields.

### Phase 2 test results
```
27 passed, 11 warnings in 2.18s
```

The warnings are JWT `InsecureKeyLengthWarning` from the test secret (30
bytes); harmless in tests (the test secret is set in `conftest.py`).

## Running tests

```bash
# From the backend directory:
pytest                              # all tests
pytest app/tests/test_workflow.py   # workflow engine only
pytest -k approval                  # tests matching "approval"
pytest --cov=app                    # with coverage
```

## Test fixtures (`conftest.py`)

- `db` — a fresh SQLite database per test (created via `init_db()`, disposed
  after the test). Forces `DATABASE_URL=sqlite:///./test_davance.db`.
- `client` — a FastAPI `TestClient` backed by the test database.
- `owner_token` / `editor_token` / `viewer_token` — a user + JWT for each
  role, for RBAC tests.

## Coverage targets (per the implementation plan)

| Module | Target | Phase 2 status |
|---|---|---|
| `workflow/` | ≥80% | Covered by `test_workflow.py` (10 tests) |
| `auth/` | ≥90% | Covered by `test_auth.py` (7 tests) |
| `db/` | ≥80% | Covered indirectly via workflow + auth tests |
| `agents/` | ≥70% | Covered by `test_agents.py` (7 tests) |
| `routers/` | ≥70% | Covered indirectly via `test_auth.py` endpoint tests |

Run `pytest --cov=app --cov-report=term-missing` for a per-file breakdown.

## What Phase 2 tests prove

1. **The state machine is deterministic** — `advance()` moves PENDING tasks
   to QUEUED only when dependencies are SUCCEEDED and gates are APPROVED.
2. **Dependencies are enforced** — a downstream task stays PENDING when its
   upstream is not SUCCEEDED.
3. **Approval gates block** — stage 7 (Resolve Timeline) is not created
   until the owner APPROVES stage 6 (Editing Plan Approval).
4. **Idempotency** — calling `advance()` twice does not duplicate work; the
   DB UNIQUE constraint on `idempotency_key` prevents duplicate tasks.
5. **SUPERSEDED cascade** — REQUEST_CHANGES on the editing plan supersedes
   downstream tasks and creates a new upstream version.
6. **Retries** — a failing task retries up to 3 times, then moves to FAILED.
7. **Reaper** — a RUNNING task with a stale heartbeat is re-queued.
8. **RBAC** — viewer cannot approve (403); editor can create projects; owner
   can approve.
9. **Source-of-truth** — `source='unknown'` on a measured field (e.g.
   `duration_seconds`) is rejected; on a creative field (e.g. `summary`) it
   is accepted.
10. **Audit log** — every transition writes an `events` row.

## Deferred to later phases

- **Integration tests with real Postgres + Redis** (Phase 7): the dev/test
  path uses SQLite + fakeredis; production uses Postgres + Redis. The models
  are portable via `JsonBIfPostgresElseJson`.
- **Resolve Controller tests** (Phase 3): on the editing workstation, against
  a real Resolve project.
- **End-to-end with real media** (Phase 3+): real FFprobe/PySceneDetect/
  Whisper on sample footage.
- **Failure drills** (Phase 7): missing media, NAS failure, Resolve
  disconnect, API key revoked, render failure, QC failure, owner rejection,
  restart + recovery.
- **Frontend tests** (Playwright): Phase 2 ships the frontend scaffold; the
  Playwright suite is added in Phase 7 (or when the owner requests earlier
  coverage).

## CI (target for Phase 7)

- On push: lint + type-check + unit tests + integration tests.
- Nightly: end-to-end + a sample failure drill.
- Pre-release: the full Phase 7 drill suite.
