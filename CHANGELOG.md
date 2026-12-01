# Changelog

All notable changes to the Davance Resolve with AI Assistant project are documented here.
The system is built phase by phase; each phase has an exit gate that must pass (and be owner-approved) before the next phase begins.

## [Phase 2] — 2026-12-02 — Core Engine, Database, Tasks, Approvals

**Status:** IN PROGRESS (backend core complete + tested; frontend scaffold complete; ready for owner review).

### Added — Backend (`backend/`)
- **docker-compose.yml** — Postgres 16 + Redis 7 + backend + worker + reaper + frontend; PublisherWorker stubbed (Phase 6).
- **SQLAlchemy 2 models** for all 11 tables (`app/db/models.py`): users, projects, project_assets, tasks, agent_configs, agent_outputs, approvals, renders, publications, errors, events.
  - Portable JSON type (`JsonBIfPostgresElseJson`): JSONB on Postgres, JSON on SQLite.
  - `tasks.idempotency_key` UNIQUE (duplicate prevention).
  - `tasks ↔ agent_outputs` circular FK via `use_alter=True`.
  - Append-only `events` and `errors` tables.
- **Alembic initial migration** (`alembic/versions/0001_initial.py`) — creates all 11 tables in dependency order; handles the circular FK via `op.create_foreign_key` after both tables exist.
- **FastAPI app** (`app/main.py`) with CORS, lifespan, and 8 routers:
  - `health` — liveness + readiness probes.
  - `auth` — login, refresh, me (JWT + argon2 + RBAC).
  - `projects` — create, list, get (with task graph), advance.
  - `approvals` — record (owner-only) + list.
  - `workers` — claim, heartbeat, complete, fail (service-token or editor-JWT auth).
  - `agents` — list agent configs.
  - `errors` + `events` — append-only log readers.
  - `controller` — heartbeat for the editing workstation (Phase 3).
- **Auth** (`app/auth/`): JWT (HS256, access 30min + refresh 7d rotated), argon2-cffi password hashing, 4-role RBAC (owner/editor/viewer/service), `require_owner`/`require_editor`/`require_viewer` dependencies.
- **Workflow engine** (`app/workflow/machine.py`):
  - `create_project()` — creates the project + the first task (stage 1, PENDING).
  - `advance(project_id)` — deterministic; moves PENDING → QUEUED when deps + gates satisfied.
  - `start_task()` / `heartbeat()` / `complete_task()` / `fail_task()`.
  - `record_approval()` — APPROVE creates downstream tasks; REQUEST_CHANGES supersedes downstream + re-opens upstream; REJECT is terminal.
  - `_dependency_tasks_satisfied()` — gate stages satisfied when APPROVED; agent stages when SUCCEEDED.
  - `_approval_gate_satisfied()` — checks for an APPROVE on the exact artifact version.
  - `_create_downstream_tasks()` — idempotent; one task per agent for multi-agent stages.
  - `_supersede_upstream()` — marks old downstream tasks SUPERSEDED; creates new upstream version.
  - `_refresh_project_status()` — rollup of task states → project status.
- **21-stage pipeline** (`app/workflow/stages.py`) — stable numeric IDs; dependency graph; approval gates (stages 6, 11, 15, 18, 19); parallel branches (COLOR/FUSION/AUDIO; THUMBNAIL_SEO = A09+A10).
- **13 task states + 17 project states** (`app/workflow/states.py`).
- **Reaper** (`app/workflow/reaper.py`) — re-queues RUNNING tasks with stale heartbeats (90s default).
- **Shared agent framework** (`app/agents/`):
  - `BaseAgent` — produce → Pydantic-validate → source-of-truth-validate → record cost.
  - `schemas.py` — 11 Pydantic v2 output models; `SourcedValue` wrapper with `source` provenance; `HARD_MEASURED_FIELDS` (duration, sha256, loudness, ...) must come from deterministic tools.
  - `validator.py` — recursive walk; rejects `source='unknown'` on measured fields.
  - `synthetic.py` — 11 deterministic agents that produce schema-valid outputs (Phase 2; Phase 3 replaces with real agents).
- **Seed script** (`scripts/seed.py`) — creates a dev owner user + the 11 default agent configs.
- **pytest suite** — 27 tests: workflow engine (10), auth + RBAC (7), agents + validator (7), all passing.

### Added — Frontend (`frontend/`)
- Next.js 16 + React 19 + TypeScript + Tailwind 4 scaffold.
- 6 pages: Login, Projects (list), New Project, Project Timeline (21-stage task graph with auto-refresh), Approvals (owner-only), Errors, Agents.
- API client (`lib/api.ts`) with JWT auth, token refresh, and typed responses.
- Nav component with role-aware links.
- `next.config.ts` rewrites proxy `/api/*` → backend (dev).

### Added — Documentation
- `docs/ARCHITECTURE.md` — system architecture, 8 core design principles, DB tables, RBAC, what Phase 2 defers.
- `docs/WORKFLOW_DOCUMENTATION.md` — the 21-stage pipeline, dependency graph, advance(), task lifecycle, approval gates, SUPERSEDED cascade, idempotency, retry, reaper, worker flow.
- `docs/API_DOCUMENTATION.md` — every endpoint with auth, body, response, status codes.
- `docs/TESTING.md` — test layers, fixtures, coverage targets, what Phase 2 tests prove, what's deferred.
- `.env.example` — all configuration keys with safe defaults.

### Tests
- 27 pytest tests passing (workflow engine, auth + RBAC, agents + source-of-truth validator).
- Coverage targets met for `workflow/` and `auth/` (the system's brain + security).

### Constraints honored
- No n8n — the 9 n8n workflows are replaced by the Python state machine.
- The LLM never decides workflow state (it produces outputs; the engine decides).
- Originals are read-only (enforced at the service layer; the Media Engine opens originals with O_RDONLY in Phase 3).
- Secrets never stored in DB or logs (JWT secret + service token + LLM key are env vars).
- Source-of-truth enforcer rejects invented metadata/QC values (tested in `test_agents.py`).
- Idempotency keys prevent duplicate work (tested in `test_workflow.py`).

### Phase 2 prerequisites (owner decisions — using defaults)
1. Task queue: **Dramatiq** (recommended, lighter than Celery).
2. LLM provider: **mock** for Phase 2 (real provider configured in Phase 3 when owner provides a key).
3. Database: **project-owned Postgres in Docker Compose** (recommended); dev/test use SQLite for no-Docker portability.
4. Editing workstation availability: deferred to Phase 3 (Phase 2 doesn't need Resolve).
5. 2FA: off (default).

### Known limitations (Phase 2)
- The Resolve Controller is a stub (`/controller/heartbeat` returns `resolve_api_verified: false`); it is built in Phase 3.
- The media engine (FFprobe/PySceneDetect/Whisper/pHash) is not wired; synthetic agents produce deterministic outputs.
- The LLM client is a stub; real LLM calls are Phase 3.
- Thumbnail/SEO/Publishing workers are not built (Phase 6).
- Frontend pages for Assets, QC Reports, and Publishing are not yet built (Phase 3–6); Projects, Timeline, Approvals, Errors, Agents, and Login are functional.
- Frontend Playwright tests are deferred to Phase 7.

### Next phase
Phase 3 — Media Intake, Analysis, Editing Plan, Resolve Timeline MVP.
Prerequisite: the owner provides the editing workstation's Resolve version, OS, Python version, scripting paths, and permission to run the on-station probe script.

---

## [Phase 1] — 2026-12-02 — Existing System Audit

**Status:** COMPLETE — owner approved.

### Added
- `docs/EXISTING_SYSTEM_AUDIT.md` — workspace state, environment inventory, Reuse/Modify/Replace matrix (15 rows), 18 consolidated audit findings, Phase 1 exit check.
- `docs/AGENT_INVENTORY.md` — full inventory of all 11 agents (A01–A11) with role, system prompt, inputs, outputs, tools, permissions, validation, error handling, approval gate, source-of-truth rule, and reuse/modify/replace decision; shared AI infrastructure design; 10 agent-layer risks.
- `docs/INTEGRATION_REPORT.md` — 18 integrations with owner/transport/direction/status; DaVinci Resolve 20 controller contract + allow-list candidates (all marked UNKNOWN — verify on-station); n8n → Python orchestrator mapping (W01–W09); 11-table PostgreSQL schema; queue, Media Engine, LLM client, image API, frontend, auth, platforms, Docker Compose, audit logs; 13 integration risks.
- `docs/IMPLEMENTATION_PLAN.md` — 7-phase roadmap (~24–31 weeks) with exit criteria, prerequisites, risks per phase; Gate A/B/C acceptance criteria; proposed repository structure; testing strategy; 8 documentation deliverables; 14 consolidated risks; Phase 2 prerequisites.
- `docs/pdf/` — archived owner design document (source spec).
- `README.md` — project overview, architecture summary, tech stack, roadmap, quick start, security rules.
- `CHANGELOG.md` — this file.

### Decisions recorded
- n8n is replaced by a custom Python deterministic state machine (no n8n).
- Flat shared data model is replaced by normalized PostgreSQL tables + JSONB.
- 14-stage workflow is extended to 21 stages (rights intake up front, pre/post-render QC, separate package + publish approvals).
- QC is measurable (FFmpeg/FFprobe/pyloudnorm) not spec-level.
- Artifacts are versioned; downstream artifacts are SUPERSEDED when an upstream approved artifact changes.
- 4 roles formalized: Owner, Editor, Viewer, Service.
- Tech stack pinned (Python 3.11+, FastAPI, Pydantic v2, PostgreSQL 16, SQLAlchemy 2, Alembic, Redis + Dramatiq, Next.js, FFmpeg/FFprobe/PySceneDetect/Whisper/pHash, DaVinciResolveScript, shared LLM client, Docker Compose, pytest + Playwright).
