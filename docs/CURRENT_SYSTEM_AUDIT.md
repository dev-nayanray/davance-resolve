# CURRENT SYSTEM AUDIT — Full Baseline

**Date:** 2026-12-04
**Auditor:** Senior Software Architect (independent audit)
**Repository:** https://github.com/dev-nayanray/davance-resolve
**Commit:** ab58e14 (Phase L3)
**Test Result:** 136 passed, 0 failed, 14 warnings
**Constraint:** No code modified during this audit.

---

## 1. Architecture Overview

The system is a Python (FastAPI) + Next.js + PostgreSQL 16 + Redis 7 application that orchestrates AI-assisted video production through 24 workflow stages with 7 owner approval gates. It replaces n8n with a custom deterministic state machine. The system is designed to integrate with DaVinci Resolve Studio 20 via a separate controller service that polls the backend over HTTPS.

### Directory structure (132 tracked files)
```
backend/          — FastAPI app, agents, workflow engine, media engine, LLM client, tests
frontend/         — Next.js 16 dashboard (9 pages, no build artifacts)
resolve_controller/ — Python service for the editing workstation (probe + adapter + polling)
publisher_worker/  — Separate service for platform API publishing (stubs)
docs/             — 14 documentation files
```

### Key components
- **Workflow Engine** (`app/workflow/machine.py`): deterministic state machine, `advance()`, approvals, SUPERSEDED cascade, idempotency, reaper.
- **24-stage pipeline** (`app/workflow/stages.py`): Project Intake → ... → Final Delivery, 7 owner gates.
- **11 agents** (`app/agents/`): A01–A11, registered in `synthetic.py`. 10 use real implementations (A02–A11), A01 is a synthetic class that calls the LLM.
- **LLM Client** (`app/ai/client.py`): Mock provider (default) + real OpenAI provider (Chat Completions API + JSON output + vision + cost + retry).
- **Media Engine** (`app/media/`): FFprobe, SHA-256, pHash, PySceneDetect, Whisper, librosa, pyloudnorm, ffmpeg audio cleanup, OTIO export, Pillow thumbnails.
- **Render Pipeline** (`app/render/`): 3 presets (youtube_16x9, shorts_9x16, master), mock renderer (ffmpeg), post-render QC (13 checks), delivery report (PDF).
- **Resolve Controller** (`resolve_controller/`): probe script, 17-command allow-list adapter, polling service. **Never run on-station.**
- **PublisherWorker** (`publisher_worker/`): platform adapter stubs (YouTube/Facebook/Instagram), polling service. **All stubs.**

---

## 2. Database

11 tables created via SQLAlchemy 2 models + one Alembic migration (`0001_initial.py`):
`users`, `projects`, `project_assets`, `tasks`, `agent_configs`, `agent_outputs`, `approvals`, `renders`, `publications`, `errors`, `events`.

**Verified:** all 11 tables exist; `tasks.idempotency_key` is UNIQUE; `events` and `errors` are append-only; JSONB-on-Postgres / JSON-on-SQLite portable type works.

**Missing from the proposal's schema (section 5):** `shots` and `media_files` tables. The proposal calls for separate `shots` and `media_files` tables; the implementation stores shot data inside the A02 `agent_outputs.output_json` (JSONB) and media metadata in `project_assets.metadata_json` (JSONB). This is a design decision, not a bug — the data is stored, just not in separate tables.

**Migration is STALE:** The Alembic migration `0001_initial.py` was created when the pipeline had 21 stages. The pipeline now has 24 stages (Gap A added COLOR_APPROVAL and AUDIO_APPROVAL). However, since `tasks.stage` is an `Integer` (not an enum in the DB), the migration does NOT need updating — the stage integers are stored as plain ints. The migration includes `color_grade` and `audio_mix` in the `ApprovalType` enum, so it is correct. **No migration update needed.**

---

## 3. Workflow Engine

**Implemented and tested:**
- 24-stage pipeline with stable IntEnum IDs.
- Dependency graph (STAGE_DEPENDENCIES).
- 7 approval gates (APPROVAL_GATES) including 2 self-gates (stage 13 Final Rights Review).
- `advance(project_id)`: PENDING → QUEUED when deps + gates satisfied.
- `start_task()` / `heartbeat()` / `complete_task()` / `fail_task()`.
- `record_approval()`: APPROVE → creates downstream; REQUEST_CHANGES → supersedes + re-opens upstream; REJECT → terminal.
- Self-gate handling (agent runs first → SUCCEEDED → owner approves → APPROVED).
- Idempotency keys (`tasks.idempotency_key` UNIQUE).
- SUPERSEDED cascade.
- Retry with backoff (3 attempts → FAILED; 2 correction rounds → NEEDS_REVIEW).
- Reaper (zombie heartbeat > 90s → re-queue).
- Audit events (every transition logged).

**Tested:** 10 workflow tests + 11 failure drills = 21 tests covering all transitions.

---

## 4. Agents

### Registry (`app/agents/synthetic.py`)
All 11 agents are registered. 10 use `*_real.py` implementations; A01 uses `A01Synthetic` (which calls the LLM internally).

| Agent | Class | LLM-wired | Implementation status |
|---|---|---|---|
| A01 | A01Synthetic | ✅ | LLM for brief + status summary; deterministic fallback |
| A02 | A02Real | ✅ | Media Engine (FFprobe, pHash, PySceneDetect, Whisper) + LLM best-shot score |
| A03 | A03Real | ✅ | LLM for creative blueprint (hook, roles, pacing); deterministic fallback |
| A04 | A04Real | ✅ | FFmpeg color analysis + LLM LUT selection from allow-list |
| A05 | A05Real | — | Deterministic Fusion template plan from KNOWN_FUSION_TEMPLATES |
| A06 | A06Real | — | librosa + pyloudnorm loudness measurement; A08 rights interlock |
| A07 | A07Real | — | Pre-render QC: 8 checks (resolution, fps, AR, missing media, audio, codec, duration, rights) |
| A07 (post) | A07PostRenderReal | — | Post-render QC: 13 checks (file_exists, ffprobe, resolution, fps, AR, duration, audio_sync, black_frames, freeze_frames, render_complete, loudness, true_peak, corrupt_file, checksum) |
| A08 | A08Real | — | Deterministic rights rules; CLEARED requires recognized license + evidence file |
| A09 | A09Real | ✅ | Pillow image generation + LLM for concepts/text; exactly 3 variations |
| A10 | A10Real | ✅ | LLM for titles/description; chapters from verified A03 timecodes; keyword volumes labeled "Estimated" |
| A11 | A11Real | — | 3 platform packages + manual delivery zip; AI-content disclosure flag |

### Source-of-truth validator (`app/agents/validator.py`)
Every agent output is validated: Pydantic schema + recursive `SourcedValue` check. Measured fields (duration, sha256, loudness, etc.) must have `source` in {ffprobe, ffmpeg, pyscenedetect, phash, pyloudnorm, whisper, librosa, sha256}. `source='unknown'` on a HARD_MEASURED_FIELD is rejected.

---

## 5. LLM Client

### Mock provider (default)
Produces deterministic, schema-valid outputs for A01, A02, A03, A04, A09, A10 using measured facts + heuristics. Never invents measured values.

### OpenAI provider (real, implemented)
Calls `POST /v1/chat/completions` with:
- `response_format: { type: "json_object" }`
- JSON schema injected into system prompt
- Vision: base64 image_url content blocks
- Cost tracking: per-model rate table
- Retry: 3 attempts on 429/5xx/timeout; non-retryable 4xx returns immediately
- Pydantic validation of response

**Tested:** 9 tests with mocked httpx (no real API calls). All pass.

---

## 6. Media Engine

**Implemented:** FFprobe metadata extraction, SHA-256, pHash (duplicate detection), PySceneDetect scene cuts, faster-whisper transcription, proxy generation, frame extraction, audio cleanup (afftdn + loudnorm), color analysis (numpy/opencv), OTIO export, Pillow thumbnail generation.

**Original-media protection:** `_assert_writable_folder()` rejects writes to `02_Raw_Footage`, `03_Audio`, `04_Images`, `05_Stock_Media`. OS-level chmod was removed (it broke intake); enforcement is at the service layer only.

---

## 7. Resolve Controller

**Code complete, never verified on-station.**
- Probe script (`probe/verify_api.py`): lists API methods, optional test project, writes `RESOLVE_API_VERIFIED.json`.
- Adapter (`controller/adapter.py`): 17-command allow-list (no delete), .drp backup before critical commands, defensive Result type.
- Polling service (`controller/main.py`): polls `/controller/pending_commands` every 2s, posts results.
- Backend client (`app/resolve/client.py`): `ResolveControllerClient.enqueue()` + `get_result()`.
- Backend endpoints (`app/routers/misc.py`): `/controller/pending_commands`, `/controller/result`, `/controller/heartbeat`.

**Critical:** The adapter stays in stub mode (returns `ok=False, error='resolve-api-not-verified'`) until `RESOLVE_API_VERIFIED.json` exists. This file is never created on the dev sandbox.

---

## 8. Render Pipeline

**Mock renderer (dev):** ffmpeg produces real .mp4/.mov files at preset resolutions. Tested with corrupt/zero-frame flags.

**Production renderer:** enqueues `render_add_job` + `render_start` to the Resolve Controller. **Never tested** (no Resolve). The dispatcher's production path creates a `MockRenderResult` with empty sha256/size — the actual file metadata is filled in by post-render QC.

**Post-render QC:** 13 deterministic checks using ffprobe/ffmpeg/pyloudnorm/sha256. Tested with clean renders, corrupt files, zero-frame renders, and 3 defect clips (black frames, loud audio, audio sync drift).

**Delivery report:** PDF generated with reportlab. Summarizes project, renders, QC reports, rights, approvals.

---

## 9. Publishing

**Platform adapters:** ALL STUBS. `publish_to_youtube`, `publish_to_facebook`, `publish_to_instagram` return `error: 'platform-API-not-configured'` even when credentials are present. The real upload logic is not implemented.

**Manual delivery:** Working. A11 produces a zip with video + thumbnail + per-platform metadata + README. The owner can download it and upload manually.

**PublisherWorker:** Polls `/publishing/pending` + posts results. The worker is disabled in docker-compose.yml. The endpoints exist and are tested.

---

## 10. Dashboard (Frontend)

**9 pages** implemented as Next.js components: Login, Projects list, New Project, Project Timeline (24-stage task graph), Approvals, Assets & Rights, QC Reports, Publishing, Agents, Errors.

**Not built:** The frontend has never been compiled (`npm install` / `npm run build` never run). There is no `package-lock.json`, no `node_modules`, no `.next` directory. The TypeScript/React code exists but has never been type-checked or built.

**API connections:** `frontend/lib/api.ts` has typed API calls for all backend endpoints. The Next.js rewrites proxy `/api/*` to the backend.

---

## 11. Authentication & Security

**Implemented:** JWT (access + refresh, rotated), argon2 password hashing, 4-role RBAC (owner/editor/viewer/service), service token for controller/worker.

**Secrets:** `.env.example` has placeholders. The actual `.env` is gitignored. The JWT secret in tests is 30 bytes (triggers a warning but is not a vulnerability in tests).

**Missing:** Rate limiting is not implemented. No CORS configuration test. No HTTPS enforcement in dev (the reverse proxy / Caddy is not configured).

---

## 12. Deployment

**Docker Compose:** 6 services (postgres, redis, backend, worker, reaper, frontend). PublisherWorker is commented out.

**Critical disconnection:** The worker service runs `dramatiq app.agents.synthetic` — but there are NO Dramatiq actors defined anywhere in the codebase. The `app/agents/synthetic.py` module has no `@dramatiq.actor` decorators. The docker-compose worker command will fail immediately because Dramatiq finds no actors to consume.

**The actual worker mechanism is HTTP-based:** workers poll `GET /workers/claim?agent_id=A02`, run the agent inline via `POST /workers/{task_id}/complete`, and post failures via `POST /workers/{task_id}/fail`. This is a REST polling pattern, NOT a Dramatiq message queue. The Dramatiq dependency and the docker-compose worker command are disconnected from the actual implementation.
