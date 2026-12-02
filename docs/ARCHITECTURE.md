# ARCHITECTURE

**Phase 2 — Core Engine, Database, Tasks, Approvals**

## System architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Owner Dashboard (Next.js)                     │
│  Projects │ Timeline │ Approvals │ Errors │ Agents │ Login          │
└────────────────────────────┬────────────────────────────────────────┘
                             │ HTTPS (JWT)
┌────────────────────────────▼────────────────────────────────────────┐
│                     FastAPI Backend (Python 3.12)                    │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐  │
│  │  Routers │→│ Workflow │→│  Agents  │→│ Validator│→│   DB     │  │
│  │ (auth,   │ │  Engine  │ │ (11 syn.)│ │ (source- │ │ (11 tbl) │  │
│  │ projects,│ │ (state   │ │          │ │  truth)  │ │          │  │
│  │ approvals│ │  machine)│ │          │ │          │ │          │  │
│  │ workers, │ │          │ │          │ │          │ │          │  │
│  │ errors)  │ │          │ │          │ │          │ │          │  │
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘ └──────────┘  │
└────────────────────────────┬────────────────────────────────────────┘
                             │ TCP
              ┌──────────────┴──────────────┐
              ▼                             ▼
     ┌──────────────┐              ┌──────────────┐
     │ PostgreSQL 16│              │  Redis 7     │
     │  (11 tables) │              │  (broker)    │
     └──────────────┘              └──────────────┘
                                           │
                                    ┌──────▼──────┐
                                    │  Dramatiq   │
                                    │  Workers    │
                                    └─────────────┘
                                           │
                                    ┌──────▼──────┐
                                    │   Reaper    │
                                    │  (zombies)  │
                                    └─────────────┘

┌─────────────────────────────────────────────────────────────────────┐
│              Editing Workstation (separate machine)                 │
│  Resolve Controller polls backend over HTTPS (service token)        │
│  → DaVinciResolveScript → DaVinci Resolve Studio 20                 │
│  (Phase 3 — not built in Phase 2)                                   │
└─────────────────────────────────────────────────────────────────────┘
```

## Core design principles

### 1. The workflow engine is deterministic; the LLM never decides state

The Python state machine in `app/workflow/machine.py` is the ONLY component
that transitions task state. `advance(project_id)` reads the task graph,
finds tasks whose dependencies are SUCCEEDED and whose approval gates are
APPROVED, and transitions them to QUEUED. The LLM (or any agent) can only
*produce outputs*; it cannot transition state, bypass a gate, or approve
anything.

### 2. The 21-stage pipeline is a dependency graph

Defined in `app/workflow/stages.py`:
- 21 stages with stable numeric IDs (1–21).
- A dependency graph: each stage lists the stages that must be SUCCEEDED
  before it can run.
- Approval gates: stages 6, 11, 15, 18, 19 are owner-approval gates. A
  downstream task cannot start until the owner APPROVES the exact artifact
  version produced by the upstream stage.
- Parallel branches: COLOR (8), FUSION (9), AUDIO (10) all depend on
  RESOLVE_TIMELINE (7) and run in parallel; FINAL_RIGHTS_REVIEW (11) waits
  for all three. THUMBNAIL_SEO (16) runs A09 + A10 in parallel.

### 3. 13 task states + 17 project states (rollup)

Task states (per-task, in `app/workflow/states.py`):
`PENDING → QUEUED → RUNNING → SUCCEEDED → WAITING_APPROVAL → APPROVED`
`CHANGES_REQUESTED`, `REJECTED`, `FAILED`, `BLOCKED`, `NEEDS_REVIEW`,
`SUPERSEDED`, `CANCELLED`.

Project states (per-project, for the dashboard): CREATED, MEDIA_RECEIVED,
ANALYZING, PLANNING, EDITING, COLOR, FUSION, AUDIO, RIGHTS_REVIEW, QC,
EXPORTING, READY_FOR_APPROVAL, APPROVED, PUBLISHED, COMPLETED, FAILED,
NEEDS_REVIEW. Computed as a rollup of the project's task states.

### 4. Idempotency keys prevent duplicate work

Every task has an `idempotency_key` derived from
`(project_id, stage, input_version, agent_id)`. The key is UNIQUE in the
DB. Re-running a stage with the same key returns the existing task — no
duplicate agent runs, no duplicate outputs.

### 5. SUPERSEDED cascade on approved-artifact changes

When the owner REQUESTS_CHANGES on an approved artifact:
1. The gate task moves to CHANGES_REQUESTED.
2. The upstream agent task is re-opened with a new `input_version`
   (e.g. `v1.rev1`).
3. All downstream tasks that referenced the old version are marked
   SUPERSEDED.
4. When the upstream agent produces a new version, new downstream tasks
   are created with the new version.

### 6. Source-of-truth enforcement

Every agent output is validated by `app/agents/validator.py`:
- Pydantic schema validation (the output must match the agent's declared
  Pydantic model).
- Source-of-truth walk: every "measured" field (duration, sha256,
  loudness, frame rate, scene cuts, ...) must carry a `source` provenance
  from a deterministic tool (ffprobe, ffmpeg, pyscenedetect, phash,
  pyloudnorm, whisper, sha256). `source='unknown'` on a measured field is
  REJECTED.
- Creative fields (summary, suggestions) allow `source='unknown'`.

This enforces the hard rule: AI never invents media metadata, license
evidence, technical QC values, or keyword search volumes.

### 7. Approval gates are versioned

An approval records the exact `artifact_version` it approves. A downstream
task references that version. If the artifact changes (REQUEST_CHANGES),
the old approval no longer satisfies the gate for the new version.

### 8. Append-only audit log

Every state transition, every approval, every controller call is an
`events` row. The `errors` table is also append-only. The dashboard's
Errors page surfaces these rows; the Agent Settings page shows cost and
retry stats from `agent_outputs`.

## Database (11 tables)

| Table | Purpose |
|---|---|
| `users` | Owner / Editor / Viewer / Service; argon2-hashed passwords; RBAC. |
| `projects` | Project metadata + rollup status; UUID primary key. |
| `project_assets` | Files in the 14 folder structure; sha256; rights_state; FFprobe metadata (JSONB). |
| `tasks` | One row per task; idempotency_key UNIQUE; 13-state enum; heartbeat for reaper. |
| `agent_configs` | Per-agent config (system prompt, schema, model, cost caps, tool allow-list). |
| `agent_outputs` | Per-agent output (JSONB); token/cost tracking; validation status. |
| `approvals` | Owner decisions (APPROVE / REQUEST_CHANGES / REJECT) with artifact version. |
| `renders` | Rendered files (preset, sha256, codec, fps, qc_status). |
| `publications` | Per-platform publish status; manual-delivery path. |
| `errors` | Append-only error log with context (JSONB). |
| `events` | Append-only audit log of every state transition. |

The `tasks ↔ agent_outputs` circular foreign key uses `use_alter=True` so
both SQLite (dev) and PostgreSQL (production) can create and drop the
tables. JSON columns use `JsonBIfPostgresElseJson` (JSONB on Postgres,
JSON on SQLite) for portable storage.

## Auth + RBAC

- JWT (HS256) in HttpOnly cookies for the dashboard; short-lived access
  (30 min) + long-lived refresh (7 days, rotated on each refresh).
- Password hashing: argon2-cffi (argon2id).
- 4 roles: `owner` (full control; ONLY role that can approve/publish),
  `editor` (execute + fix tasks), `viewer` (read-only), `service`
  (restricted worker/controller access; cannot log in via dashboard).
- Service token for the Resolve Controller (Phase 3) and workers.

## What Phase 2 does NOT include (deferred)

- **Resolve Controller** (Phase 3): the editing-workstation service that
  polls the backend and drives DaVinci Resolve. Phase 2 ships a
  `/controller/heartbeat` endpoint that returns `resolve_api_verified: false`.
- **Real media engine** (Phase 3): FFprobe/PySceneDetect/Whisper/pHash.
  Phase 2 uses synthetic agents that produce deterministic, schema-valid
  outputs.
- **Real LLM provider** (Phase 3): Phase 2 uses synthetic agents (no LLM
  calls). The shared LLM client is stubbed.
- **Thumbnail/SEO/Publishing workers** (Phase 6).
- **Real renders + QC** (Phase 4–5).

Phase 2 proves the engine, the gates, the SUPERSEDED cascade, idempotency,
the reaper, RBAC, and the dashboard — the system's brain — without any
external dependencies beyond Postgres + Redis.
