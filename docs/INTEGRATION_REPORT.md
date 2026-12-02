# INTEGRATION REPORT — Davance Resolve with AI Assistant

**Phase:** 1 of 7 (Existing System Audit)
**Date:** 2026-12-02
**Status:** COMPLETE — awaiting owner approval before Phase 2
**Scope:** Define every external integration the system requires, the contract each must satisfy, the architectural rules it must obey, and the UNKNOWNs that must be verified on-station before that integration is committed. No code is written in this phase.

---

## 1. Integration overview (matrix)

| # | Integration | Owner of component | Transport | Direction | Status |
|---|---|---|---|---|---|
| I-01 | DaVinci Resolve Studio 20 | Editing workstation | `DaVinciResolveScript.py` (in-process) | Resolve Controller → Resolve | **UNKNOWN — verify on-station** |
| I-02 | Resolve Controller ↔ Backend | Project (us) | HTTPS polling + service token | Editing PC polls backend | Spec defined; verify in Phase 3 |
| I-03 | Workflow orchestrator (Python) | Project (us) | In-process | n/a | Replaces n8n |
| I-04 | PostgreSQL 16 | Project (us, Docker Compose) | TCP (psycopg) | Backend → DB | Spec defined; install in P02 |
| I-05 | Redis 7 | Project (us, Docker Compose) | TCP | Backend + workers → Redis | Spec defined; install in P02 |
| I-06 | Task queue (Dramatiq) | Project (us) | Redis broker | Backend enqueues, workers consume | Spec defined; install in P02 |
| I-07 | Media Engine (FFmpeg/FFprobe/PySceneDetect/Whisper/pHash) | Project (us) | Subprocess + Python libs | Backend/agents → tools | Spec defined; install pyscenedetect + whisper + imagehash in P02 |
| I-08 | Shared LLM client | Project (us) | HTTPS, JSON + vision | Backend → LLM provider | Spec defined; provider/model TBD by owner in P02 |
| I-09 | Image-generation API | External (owner-configured) | HTTPS | A09 → image API | Spec defined; provider TBD in P06 |
| I-10 | Pillow (image compositing) | Project (us) | In-process | A09 compositor | Installed |
| I-11 | Next.js dashboard | Project (us) | HTTP/HTTPS to backend | Browser → frontend → backend | Spec defined; scaffold in P02 |
| I-12 | Auth (JWT + RBAC) | Project (us) | HTTP + JWT | All API calls | Spec defined; build in P02 |
| I-13 | YouTube Data API | External | HTTPS OAuth2 | PublisherWorker → YouTube | Phase 6; manual-delivery fallback exists |
| I-14 | Facebook Graph API | External | HTTPS OAuth2 | PublisherWorker → Facebook | Phase 6; manual-delivery fallback exists |
| I-15 | Instagram Graph API | External | HTTPS OAuth2 | PublisherWorker → Instagram | Phase 6; manual-delivery fallback exists |
| I-16 | Filesystem (project folders) | Editing workstation + project NAS | OS file access | All components | Spec defined; structure enforced in P03 |
| I-17 | Docker Compose (Postgres + Redis + backend + workers) | Project (us) | Container network | Orchestration | Spec defined; build in P02 |
| I-18 | Audit logs + backups | Project (us) | DB rows + filesystem | Append-only | Spec defined; build in P02 |

---

## 2. DaVinci Resolve 20 integration (I-01, I-02) — the critical integration

### 2.1 Architecture

```
+--------------------------+         HTTPS (poll)         +-----------------------------+
|  Editing workstation     |  ---------------------------  |  Backend (FastAPI)         |
|  - DaVinci Resolve 20    |  <-- service token header --   |  - FastAPI                  |
|  - DaVinciResolveScript  |  --> POST /controller/jobs    |  - Workflow engine          |
|  - Resolve Controller    |  <-- GET  /controller/heartbeat|  - Postgres + Redis         |
|    (Python service)      |                               |  - Agents                  |
+--------------------------+                               +-----------------------------+
```

Hard rules (from the new prompt):
- The editing workstation **polls** the backend over HTTPS using a service token. The controller **does not listen on an inbound port**.
- The controller runs **one Resolve command at a time** (a single in-process `DaVinciResolveScript` call).
- The controller uses an **allow-listed** command set. **No delete command** is in the allow-list.
- Before each critical operation, the controller verifies the **project identity** (project name + a stored project UUID inside the project's metadata) and creates a `.drp` backup in `14_Archive`.
- After each operation, the controller saves the project and reports the result.
- The controller documents API-supported, file-based, and manual-assisted capabilities **separately**. We do not claim Resolve can fully automate every audio mix, transition, tracking, or creative operation.

### 2.2 Connection contract (Python pseudocode, to be implemented in Phase 3)

```python
import DaVinciResolveScript as dvr

def connect() -> "Resolve" | None:
    resolve = dvr.scriptapp("Resolve")
    return resolve  # None if Resolve is not running or no project is open

def assert_version(resolve, expected_major: int = 20) -> Result:
    version_str = resolve.GetVersion()  # UNKNOWN — verify on-station
    ...
```

Every controller call returns `Result(ok: bool, value: Any, error: str | None, method: str, version: str, duration_ms: int)`. The backend records `Result` in `events`.

### 2.3 Allow-listed commands (target — every entry must be verified on-station)

Each command below is a **candidate** for the allow-list. Before it is committed, Phase 3 must verify that the method exists on the installed Resolve version AND that the method's return contract matches what we expect. Methods that fail verification are removed from the allow-list and replaced with a file-based or manual-assisted equivalent.

| Area | Candidate method (public API) | Verified? | Fallback if not verifiable |
|---|---|---|---|
| Connect | `dvr.scriptapp("Resolve")` | UNKNOWN — verify | (none — controller cannot run without it) |
| Version | `resolve.GetVersion()` | UNKNOWN — verify | hardcode from Help → About |
| Project list | `resolve.GetProjectManager().GetProjectListInCurrentFolder()` | UNKNOWN — verify | manual: owner opens project |
| Open project | `pm.OpenProject(name)` or `pm.LoadProject(name)` | UNKNOWN — verify | manual: owner opens project in UI |
| Create project | `pm.CreateProject(name)` | UNKNOWN — verify | manual |
| Save project | `project.SaveProject()` or `pm.SaveProject()` | UNKNOWN — verify | manual save |
| Export `.drp` | `project.ExportProject(filePath, withMedia=False)` | UNKNOWN — verify | manual export |
| Media pool: import clips | `mediaPool.AddClipsToMediaPool(clips)` | UNKNOWN — verify | manual import via UI |
| Media pool: add folder | `mediaPool.AddSubFolder(name)` | UNKNOWN — verify | manual |
| Set current timeline | `mediaPool.CreateTimelineFromClips(name, clips)` | UNKNOWN — verify | manual timeline creation |
| Add marker | `timeline.AddMarker(frame, color, name, note, duration, ...)` | UNKNOWN — verify | manual marker |
| Apply LUT (test project only) | `clip.SetLUT(nodeId, lutPath)` or similar | UNKNOWN — verify | manual LUT in UI |
| Render: add job | `project.AddRenderJob(settingsDict)` | UNKNOWN — verify | manual render in Deliver page |
| Render: start | `project.StartRendering()` or `project.StartRendering(index)` | UNKNOWN — verify | manual render |
| Render: status | `project.GetRenderJobStatus(index)` / `project.IsRenderingInProgress()` | UNKNOWN — verify | poll output file existence + size growth |
| Render: delete job | **DISALLOWED** (no delete command in allow-list) | n/a | n/a |
| Delete project | **DISALLOWED** | n/a | n/a |
| Delete media | **DISALLOWED** | n/a | n/a |

Known public issues the controller must defend against:
- `AddRenderJob()` has publicly reported producing green / all-zero frames with HEVC Main10 sources (various codecs). Post-render QC must sample the first/middle/last frames and the audio waveform; a zero-frame render is rejected.
- The API returns `False`/`None` silently on failure. Every controller call must check the return; on `False`/`None` it is recorded as `ok=False` with the method name and the operation is NOT considered done.
- External scripting requires Resolve Studio (the owner has Studio — confirmed requirement).
- `DaVinciResolveScript.py` is not on `PYTHONPATH` by default. The controller's launch script sets `RESOLVE_SCRIPT_API`, `RESOLVE_SCRIPT_LIB`, and `PYTHONPATH` per the editing workstation's OS.

### 2.4 Resolve Controller responsibilities

1. Connect to Resolve (verify version; report `None` if unavailable).
2. Create / open / save projects.
3. Import media and create bins (folder structure mirror of `02_Raw_Footage` etc.).
4. Build timelines (prefer OTIO / FCPXML import where appropriate).
5. Add markers.
6. Apply **supported** color operations (test project first, owner approval before live project).
7. Insert **tested** Fusion templates (test project first).
8. Manage render jobs (add, start, status; never delete).
9. Export `.drp` project backups (before critical ops, into `14_Archive`).
10. Report status (heartbeat + per-job result).

### 2.5 What the controller will NOT do (per the prompt's honesty rules)

- Fully automate audio mixing, transitions, tracking, or other creative operations that the API does not deterministically support. For each such operation, the controller offers a "stage the change in a test project + prompt the owner to apply manually" path.
- Delete anything.
- Publish anything.
- Decide workflow state.
- Run more than one Resolve command at a time.

### 2.6 OTIO / FCPXML timeline import (preferred path)

The new prompt says: "Prefer timeline import through OTIO or FCPXML where appropriate." Concrete plan:
- A03's editing blueprint is serialized to OpenTimelineIO (OTIO) by the backend.
- The Resolve Controller imports the OTIO into Resolve using Resolve's native OTIO import (verify on-station that the installed version supports OTIO import; if not, fall back to FCPXML or to clip-by-clip `CreateTimelineFromClips`).
- This is the *preferred* path because it preserves shot order, timecodes, and markers; the controller still verifies the imported timeline's clip count and total duration against the blueprint before reporting success.

### 2.7 UNKNOWNs for Resolve (must be verified before Phase 3 commits any controller method)

- The exact installed Resolve version (Help → About DaVinci Resolve on the editing workstation).
- The OS of the editing workstation (Windows / macOS / Linux) — affects path separators, env var syntax, and some method names.
- The exact Python version that Resolve's `fusionscript` library was built against (3.10–3.12 expected to work; 3.13 may fail).
- The exact filesystem paths to `DaVinciResolveScript.py`, the `Modules` folder, and the `fusionscript` library.
- The exact required environment variables and their values.
- The exact list of methods available in the installed version (the source of truth is the installed `Modules/DaVinciResolveScript.py` + the `Readme.txt` in `Developer/Scripting/`).
- Whether OTIO import is natively supported in the installed version (yes / no / partial).
- Whether the editing workstation has network access to reach the backend over HTTPS (the controller *polls*, so it needs outbound HTTPS to the backend host).

**Phase 3 first task (Resolve verification sub-task):** On the editing workstation, the owner (or the developer with owner's permission) runs a small probe script that:
1. Imports `DaVinciResolveScript` and prints the version.
2. Lists the methods on `Resolve`, `ProjectManager`, `Project`, `MediaPool`, `Timeline`, `Gallery`.
3. Creates a test project, imports one test clip, creates a 1-clip timeline, adds a marker, exports a `.drp`, deletes the test project (manually — delete is not in our allow-list; the test project deletion happens outside our controller).
4. Records the verified method names + return contracts into a `RESOLVE_API_VERIFIED.json` file. The controller's allow-list is then generated from that JSON.

Until `RESOLVE_API_VERIFIED.json` exists, the controller stays in **stub mode** (returns `ok=False, error='resolve-api-not-verified'` for every command). Phase 3 cannot pass Gate A without this file.

---

## 3. Workflow orchestrator — n8n replacement (I-03)

### 3.1 Decision
The PDF specified 9 n8n workflows (W01–W09). The new prompt requires: "Do NOT use n8n. Replace all nine proposed n8n workflows with code inside the custom Python orchestrator. The workflow engine must enforce gates and task order deterministically. The LLM must never decide workflow state or bypass approval rules."

### 3.2 Mapping: 9 n8n workflows → 1 Python orchestrator

| n8n workflow (PDF) | Replaced by (Python orchestrator) |
|---|---|
| W01 Project Intake | `WorkflowStage.project_intake()` + `Media.scan_folder()` |
| W02 Media Analysis | `WorkflowStage.media_scan()` + `A02.run()` |
| W03 Editing Plan | `WorkflowStage.editing_plan()` + `A03.run()` + `ApprovalGate.editing_plan` |
| W04 Resolve Timeline | `WorkflowStage.resolve_timeline()` + `ResolveController.dispatch()` |
| W05 Post-Production | `WorkflowStage.color/fusion/audio()` (parallel when dependencies satisfied) + `A04/A05/A06.run()` |
| W06 Rights Review | `WorkflowStage.rights_intake()` + `A08.run()` (early) and `WorkflowStage.final_rights_review()` + `A08.run()` (pre-render) |
| W07 QC & Export | `WorkflowStage.pre_render_qc()` + `A07.run()` + `WorkflowStage.render()` + `WorkflowStage.post_render_qc()` + `A07.run()` |
| W08 Publishing Package | `WorkflowStage.thumbnail_seo()` (parallel A09 + A10) + `WorkflowStage.social_package()` + A11 + `ApprovalGate.package` |
| W09 Final Delivery | `WorkflowStage.publish_approval()` + `WorkflowStage.publish_or_manual()` + `WorkflowStage.final_delivery()` |

### 3.3 State machine contract

- `advance(project_id)`: deterministic. Reads the project's current task graph, finds the set of tasks whose dependencies are all SUCCEEDED, runs them (in parallel if independent), updates task states. The LLM is never called by `advance()` directly.
- Task states: PENDING, QUEUED, RUNNING, SUCCEEDED, WAITING_APPROVAL, APPROVED, CHANGES_REQUESTED, REJECTED, FAILED, BLOCKED, NEEDS_REVIEW, SUPERSEDED, CANCELLED.
- Idempotency: each task has an `idempotency_key` derived from `(project_id, stage, input_version)`; re-running with the same key returns the existing result.
- Worker heartbeats: workers update `tasks.heartbeat_at` every 30s; a task whose heartbeat is older than 90s and state is RUNNING is treated as a zombie and re-queued.
- Dead-letter: after 3 failed retries, the task moves to FAILED and an `errors` row is created; after 2 failed *correction* rounds, the task moves to NEEDS_REVIEW.
- Cancellation: owner can cancel any RUNNING/QUEUED task; cancellation is graceful (worker checks a `cancelled` flag).
- Safe resume: on backend restart, `advance(project_id)` is called for each project; it picks up where the task graph left off.
- Duplicate prevention: idempotency key + DB unique constraint.
- Audit events: every state transition writes an `events` row with `{task_id, from_state, to_state, by, reason, at}`.
- SUPERSEDED cascade: when an approved artifact changes (a new version is committed), all downstream tasks whose `input_version` referenced the old version are marked SUPERSEDED and re-created with the new input version.

### 3.4 Approval gates enforced in the DB

| Gate | Workflow stage | Approved artifact | Downstream effect |
|---|---|---|---|
| Editing Plan Approval | 6 | A03 editing blueprint (versioned) | Unlocks Resolve Timeline |
| Final Color Grade | (post 8) | A04 color plan (versioned) | Unlocks Render |
| Final Audio Mix | (post 10) | A06 audio plan (versioned) | Unlocks Render |
| Final Rights Review | 11 | A08 rights report (versioned) | Unlocks Pre-render QC + Render |
| Final Render Approval | 15 | rendered file (versioned) + A07 QC report | Unlocks Thumbnail/SEO + Delivery |
| Package Approval | 18 | A09 (3 thumbs) + A10 (SEO pkg) | Unlocks Publish Approval |
| Publish Approval | 19 | A11 platform packages | Unlocks PublisherWorker |

The DB enforces: a downstream task cannot transition from PENDING to QUEUED until its upstream `approval_id` row exists with `decision = APPROVE` for the exact `artifact_version` referenced.

---

## 4. Database — PostgreSQL 16 (I-04)

### 4.1 Tables (new prompt §6)
- `users` — id, email, role (owner/editor/viewer/service), hashed_password, created_at, last_login_at.
- `projects` — id, name, slug, type, status (project-level enum), owner_id, target_platforms (jsonb), target_duration, aspect_ratio, frame_rate, resolution, brief (jsonb), created_at, updated_at.
- `project_assets` — id, project_id, folder (01–14), file_path, sha256, size, mime, rights_state, evidence_pointer, attribution, metadata (jsonb from FFprobe), created_at.
- `tasks` — id, project_id, stage (1–21), agent_id, status (13-state enum), idempotency_key, input_version, output_id (FK), approval_id (FK), retry_count, heartbeat_at, cost_usd, error, created_at, updated_at.
- `agent_configs` — id, agent_id (A01–A11), version, system_prompt, schema_version, model_id, max_tokens, temperature, tool_allow_list (jsonb), permission_scope (jsonb), cost_cap_per_run, cost_cap_per_project, retry_policy (jsonb), is_active, created_at.
- `agent_outputs` — id, project_id, task_id, agent_id, config_version, input_version, output_json (jsonb), validation_status, prompt_tokens, completion_tokens, cost_usd, error, created_at.
- `approvals` — id, project_id, approval_type, artifact_id, artifact_version, decision (APPROVE/REQUEST_CHANGES/REJECT), comments, decided_by, decided_at.
- `renders` — id, project_id, task_id, preset (youtube_16x9 / shorts_9x16 / master), file_path, sha256, size, duration_seconds, codec, width, height, fps, version, qc_status, created_at.
- `publications` — id, project_id, platform, package_path, publish_status (pending/approved/published/manual/scheduled), scheduled_at, published_at, error, created_at.
- `errors` — id, project_id, task_id, error_type, message, context (jsonb), retry_count, created_at.
- `events` — id, project_id, task_id, event_type, from_state, to_state, by, reason, created_at (append-only).

### 4.2 Constraints
- `tasks.idempotency_key` UNIQUE.
- `tasks.input_version` references an `agent_outputs.id` (or a project brief version for stage 1).
- `approvals.artifact_version` references the exact `agent_outputs.input_version` or `renders.version`.
- `project_assets.file_path` CANNOT be in `02_Raw_Footage` for any row that is not a media intake record (enforced at write time).
- `users.role = 'service'` cannot log in via the dashboard; only via the controller polling endpoint.
- Append-only on `events` and `errors` (no UPDATE/DELETE without DBA permission).

### 4.3 Migrations
- Alembic manages migrations. Phase 2 creates the initial migration creating all 11 tables + indexes + constraints. Every subsequent schema change is a versioned migration. The DB is treated as immutable structure; migrations are the only way to change it.

---

## 5. Queue — Redis + Dramatiq (I-05, I-06)

### 5.1 Choice: Dramatiq (recommended) vs Celery
- Dramatiq is recommended: lighter, fewer moving parts, atomic message dispatch, well-matched to FastAPI, less magic.
- Celery is the alternative if the owner prefers its maturity and broader ecosystem.
- **Decision deferred to Phase 2 sign-off.** Either choice is acceptable per the new prompt.

### 5.2 Worker model
- One Redis database (db 0) for the broker.
- Workers run as a separate process (`dramatiq-workers` in the Docker Compose service).
- Each worker has a 30s heartbeat that updates `tasks.heartbeat_at` for the task it is running.
- A reaper process (in the backend) marks RUNNING tasks with stale heartbeats as zombies and re-queues them.
- The workflow engine enqueues tasks; workers consume and call the appropriate agent. The agent never enqueues directly.

---

## 6. Media Engine (I-07)

### 6.1 Components
- `ffprobe` — stream info, format, duration, fps, width/height, audio tracks. Used by A02 + A07.
- `ffmpeg` — proxy generation, frame sampling, `blackdetect`, `freezedetect`, `loudnorm`, transcode. Used by A02 + A07.
- `pyscenedetect` — content-aware scene-cut detection (AdaptiveDetector). Used by A02.
- `opencv-python-headless` + `imagehash` — pHash/dhash for duplicate detection. Used by A02.
- `Whisper` (faster-whisper recommended) — transcription for A02 shot logging + A06 VO timing.
- `librosa` — audio feature extraction (RMS, centroid, onset) for A02/A06.
- `pyloudnorm` — EBU R128 loudness (LUFS) + true peak (dBTP). Used by A06 + A07.
- `sha256` — file checksums for originals and renders. Used by intake + A07.

### 6.2 Hard rules
- Originals are read-only. The Media Engine opens `02_Raw_Footage` files with `O_RDONLY`. Any write attempt by any component is rejected by the file permission layer (chmod 0444 on intake).
- Proxies go to `08_Proxy_Media`. AI inputs (low-res frames, audio chunks) go to `06_AI_Assets`. Neither writes back to originals.
- The Media Engine never uploads entire raw footage to an AI provider. It sends small proxies / frames / audio chunks (configurable size cap, default 100 MB per AI call).
- The Media Engine produces the `00_project.json` manifest at intake time and updates it whenever an asset's `rights_state` changes.

---

## 7. Shared LLM client (I-08)

### 7.1 Contract
- One client, multi-provider (provider TBD in Phase 2 — owner chooses OpenAI / Anthropic / a local model / a hosted regional model).
- Structured JSON output: every agent call sends the agent's input + system prompt + a JSON schema (the agent's declared Pydantic model). The response is parsed and validated; a parse failure or schema violation returns the task as FAILED with the parse error recorded.
- Vision support: the client supports image inputs for A02 (frame sampling), A04 (scopes), A09 (thumbnail design + review), A10 (thumbnail validation).
- Cost tracking: every call records `{provider, model, prompt_tokens, completion_tokens, cost_usd}` in `agent_outputs`.
- Retry: 3 attempts with exponential backoff; provider-level errors (429, 5xx) retry; schema errors do not retry (the output is wrong, retrying is wasteful).

### 7.2 Configuration
- `agent_configs` per agent: `model_id`, `max_tokens`, `temperature`, `tool_allow_list`, `permission_scope`, `cost_cap_per_run`, `cost_cap_per_project`.
- The provider's API key lives in a secrets manager (environment variable or a Docker secret), never in the DB, never in logs, never in agent outputs.

---

## 8. Image-generation API (I-09) + Pillow (I-10)

### 8.1 Image-generation API
- Used by A09 to produce thumbnail background images and visual elements.
- Provider is owner-configured (TBD in Phase 6).
- Every generated image is recorded in `agent_outputs` with `{provider, model, prompt, seed, size, cost_usd, file_path}`.
- Generated images go to `06_AI_Assets`, composited thumbnails go to `10_Thumbnails`.

### 8.2 Pillow
- Already installed (Pillow 11.3.0).
- Used by A09 for typography, compositing, aspect-ratio fitting, color palette application.
- No network calls; purely local image manipulation.

---

## 9. Frontend — Next.js (I-11)

### 9.1 Stack
- Next.js (latest, currently 16) + React + TypeScript + Tailwind.
- Calls the FastAPI backend over HTTPS (same origin in dev via Next.js rewrites; in prod via a reverse proxy).
- Authentication: JWT in an HttpOnly cookie; role-based page access (Owner / Editor / Viewer).
- Service role never logs in via the dashboard.

### 9.2 Pages (from the new prompt)
- Projects
- New Project
- Project Timeline (the 21-stage pipeline visualization + per-task status/duration/cost/retries/errors)
- Approval Inbox (per-artifact version; APPROVE / REQUEST_CHANGES / REJECT with comments)
- Assets and Rights (asset table, rights states, evidence pointers, attribution)
- QC Reports (per-render QC report; per-check pass/fail + measured values)
- Publishing (per-platform packages; package approval separate from publish approval; manual-delivery downloads)
- Agent Settings (per-agent config: model, prompt, schema version, tool allow-list, cost caps; only owner can edit)
- Errors (project + task errors, retry counts, dead-letter queue)

### 9.3 Proxy playback
- Proxy videos generated by the Media Engine in `08_Proxy_Media` are served via a signed-URL endpoint; the dashboard shows a `<video>` player for owner preview without playing the originals.

---

## 10. Auth + secrets + HTTPS (I-12)

### 10.1 Auth
- JWT (PyJWT 2.12.1) with HttpOnly cookies; short-lived access token + long-lived refresh token; refresh rotation.
- Password hashing: argon2-cffi (already installed) — avoids adding passlib.
- Roles: Owner, Editor, Viewer, Service.
- Owner: full control, only role that can APPROVE or PUBLISH.
- Editor: execute and fix tasks (transition tasks from FAILED → QUEUED after a fix; cannot approve).
- Viewer: read-only.
- Service: restricted worker/controller access (only the controller-poll endpoint and the worker task-consume endpoint).

### 10.2 Secrets
- `.env` is for development only; production uses Docker secrets or an external secrets manager (the prompt allows the owner to choose).
- Secrets never appear in `agent_outputs`, `events`, or logs.
- The publisher worker is the only component with platform API credentials; it loads them from a secrets mount at startup and never logs them.

### 10.3 HTTPS
- The backend exposes HTTPS only (a reverse proxy or Caddy in front of FastAPI).
- The controller → backend path is HTTPS only; the controller validates the backend's certificate (pin to a known CA or a self-signed cert with the fingerprint stored in the controller's config).

### 10.4 Rate limiting + input validation
- FastAPI Pydantic v2 validation on every endpoint.
- Rate limiting: per-IP and per-token limits on the auth endpoints; per-token limits on the controller-poll endpoint (the controller polls at a fixed interval, so a token exceeding the rate limit is suspicious).

---

## 11. Social platforms (I-13, I-14, I-15)

### 11.1 Architecture
- A11 (Social Media & Distribution) prepares the packages. It has NO platform API access.
- A separate PublisherWorker is the ONLY component with platform API credentials. It runs as its own Docker Compose service.
- The PublisherWorker consumes a `publish` task only after the owner's Publish Approval is recorded in `approvals`.
- On success: `publications.publish_status = published`, `published_at` set.
- On failure: `publications.publish_status = pending` again, error recorded, task retried up to 3 times, then NEEDS_REVIEW.
- Manual delivery: at any point, the owner can download a zipped package (`{project-slug}_{platform}_vNN.zip`) containing the video, thumbnail, title, description, tags, hashtags, chapters, and a `README.md` with platform-specific upload instructions. The `publications.publish_status = manual` row records this path.

### 11.2 Platform-specific notes
- YouTube: Data API v3 (upload + metadata + thumbnail). OAuth2 refresh token stored in the PublisherWorker's secret mount.
- Facebook: Graph API (page upload). Page access token.
- Instagram: Graph API (business account; reels + feed). Instagram Graph API requires a linked Facebook page.

### 11.3 Deferment
- Platform credentials are NOT required for Gate B (a real project renders + passes QC + owner approves + delivery report). Manual delivery satisfies Gate B. Phase 6 implements the PublisherWorker, but the owner can leave it disabled and use manual delivery for as long as desired.

---

## 12. Filesystem (I-16)

### 12.1 Project root
- The project root is the editing workstation's project directory (e.g. `D:\Davance Projects\<project-slug>\` on Windows, or a NAS share).
- The 14 folders (01–14) are created at project intake by the backend (via the controller, or directly if the backend has filesystem access to the project root).
- `00_project.json` is written at the root and updated as the project progresses.

### 12.2 Backend filesystem access
- The backend can have read-only access to the project root (for proxy serving and AI input preparation) if the project root is shared with the backend's host (NFS, SMB, or local).
- The backend NEVER writes to `02_Raw_Footage`. Writes go to `06_AI_Assets`, `08_Proxy_Media`, `09_Exports`, `10_Thumbnails`, `11_SEO_Package`, `13_Reports`, `14_Archive`.
- The Resolve Controller has read-write access to `07_Resolve_Project` and `14_Archive` (for `.drp` backups).

### 12.3 Backup strategy
- `14_Archive` stores `.drp` backups taken before each critical Resolve operation.
- Database backups: nightly `pg_dump` to a backup volume; 30-day retention.
- Original media: never modified, never deleted; the owner is responsible for the original-media backup (the system can warn if a project's original media is missing at any workflow stage).

---

## 13. Docker Compose (I-17)

### 13.1 Services
- `postgres`: PostgreSQL 16, persistent volume, health check.
- `redis`: Redis 7, persistent volume.
- `backend`: FastAPI (uvicorn), connects to postgres + redis.
- `workers`: Dramatiq workers, connects to postgres + redis + LLM provider.
- `publisher`: PublisherWorker (Phase 6; disabled until platform credentials are configured).
- `frontend`: Next.js (Node).
- `reaper`: workflow reaper (background loop in the backend or a small sidecar).
- The Resolve Controller is NOT in this compose file — it runs on the editing workstation.

### 13.2 Why the editing workstation is separate
- DaVinci Resolve Studio requires a workstation-class GPU and OS-specific licensing. It cannot run as a container.
- The controller polls the backend; no inbound port is needed on the workstation.
- The workstation's only network requirement is outbound HTTPS to the backend.

---

## 14. Audit logs + backups (I-18)

- `events` table is append-only. Every state transition, every approval, every controller call, every publish is an `events` row.
- `errors` table captures retryable and dead-letter errors with full context (jsonb) but no secrets.
- Nightly `pg_dump` backups; 30-day retention; restore tested in Phase 7.
- Project `.drp` backups in `14_Archive`; the controller takes one before every critical Resolve op.
- The dashboard's Errors page surfaces `errors` rows; the Agent Settings page surfaces cost and retry stats from `agent_outputs`.

---

## 15. Integration risks (consolidated)

| # | Risk | Severity | Mitigation |
|---|---|---|---|
| IR-01 | DaVinci Resolve API methods not verified on-station before Phase 3 commits them. | Blocker | Phase 3 first task produces `RESOLVE_API_VERIFIED.json`; controller stays in stub mode until then. |
| IR-02 | Resolve returns `False`/`None` silently. | High | Every controller call returns a `Result`; `ok=False` is not "done". |
| IR-03 | `AddRenderJob()` produces zero-frame HEVC renders. | High | Post-render QC samples first/middle/last frames + audio waveform. |
| IR-04 | Editing workstation cannot reach the backend over HTTPS. | High | Document the outbound requirement; the controller supports a configurable poll interval and a backoff on network failure. |
| IR-05 | n8n was the PDF's orchestrator; team familiarity with n8n. | Medium | The Python orchestrator is more transparent (state machine in DB, observable); the dashboard's Timeline page replaces n8n's visual workflow view. |
| IR-06 | LLM provider not chosen; pricing/quotas may change. | Medium | Shared client is provider-agnostic; one provider can be swapped for another in `agent_configs`. |
| IR-07 | Platform API credentials revoked mid-publish. | Medium | PublisherWorker retries 3x, then NEEDS_REVIEW; manual delivery is always available. |
| IR-08 | Original media deleted by accident. | Critical | Originals are chmod 0444 at intake; no agent has write permission; the controller has no delete command. |
| IR-09 | Secrets leak via logs. | Critical | Secrets loaded only in the PublisherWorker and the LLM client; logging filters strip known secret patterns; `agent_outputs` validation rejects any field matching a secret regex. |
| IR-10 | Two workers pick up the same task (race). | Medium | Dramatiq's atomic dispatch + DB row-level lock on `tasks` before state transition. |
| IR-11 | Postgres data loss. | Critical | Nightly `pg_dump` + WAL archiving + 30-day retention + tested restore in Phase 7. |
| IR-12 | Whisper transcription takes too long on long footage. | Medium | Run Whisper on proxies (downscaled + mono) not originals; configurable max duration; cache transcripts. |
| IR-13 | Image-generation API rate limits. | Medium | A09 batches 3 variations; rate-limit + retry; manual fallback (designer creates thumbnails manually). |

---

## 16. UNKNOWNs that must be resolved before the relevant phase begins

| UNKNOWN | Required by phase | Resolution |
|---|---|---|
| Installed Resolve version + OS + Python + scripting paths | Phase 3 | Owner provides the workstation's `Help → About` + `Readme.txt` + `Modules/` listing |
| LLM provider + model + API key | Phase 2 | Owner configures in `agent_configs` + secrets |
| Image-generation provider + model + API key | Phase 6 | Owner configures |
| Platform API credentials (YouTube/Facebook/Instagram) | Phase 6 | Owner configures; can defer; manual delivery is always available |
| Editing workstation outbound HTTPS reachability to backend | Phase 3 | Owner confirms network path |
| Owner choice: Dramatiq vs Celery | Phase 2 | Owner approves the choice at Phase 2 sign-off |
| Owner choice: 2FA on Owner logins | Phase 2 | Optional; default off |
| Project root path on the editing workstation | Phase 3 | Owner provides |

---

## 17. Phase 1 exit (integration layer)

- Every required integration inventoried with owner, transport, direction, status: **DONE** (Section 1).
- DaVinci Resolve integration contract defined, allow-list specified, UNKNOWNs flagged: **DONE** (Section 2).
- n8n replacement mapping defined: **DONE** (Section 3).
- Database tables and constraints defined: **DONE** (Section 4).
- Queue, Media Engine, LLM client, image API, frontend, auth, platforms, filesystem, Docker Compose, audit logs all specified: **DONE** (Sections 5–14).
- Integration risks and UNKNOWNs consolidated: **DONE** (Sections 15–16).
- No code written, no dependencies installed, no Resolve operations attempted: **DONE**.

**Phase 1 integration report is complete. Awaiting owner approval before Phase 2.**
