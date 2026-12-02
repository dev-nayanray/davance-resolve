# API DOCUMENTATION

**Phase 2 — FastAPI backend**

Base URL: `http://localhost:8000` (dev) or the configured backend host.
The frontend proxies `/api/*` to the backend via `next.config.ts` rewrites.

All endpoints (except `/auth/login`, `/health`, `/health/ready`) require a
`Authorization: Bearer <JWT>` header. Role requirements are noted per endpoint.

Workers and the Resolve Controller may use `X-Service-Token: <token>` instead
of a JWT (the token is configured via `CONTROLLER_SERVICE_TOKEN`).

## Health

### GET /health
Liveness probe. Does not touch the DB.
**Response:** `{"status": "ok"}`

### GET /health/ready
Readiness probe. Verifies the DB is reachable.
**Response:** `{"status": "ready", "database": "ok"}`

## Auth

### POST /auth/login
Exchange email + password for access + refresh tokens.
**Body:** `{"email": "...", "password": "..."}`
**Response:** `{"access_token": "...", "refresh_token": "...", "token_type": "bearer", "role": "owner"}`
**Errors:** 401 invalid credentials.

### POST /auth/refresh
Rotate a refresh token into a new access + refresh pair.
**Body:** `{"refresh_token": "..."}`
**Response:** same as login.

### GET /auth/me
Return the authenticated user's profile.
**Auth:** any logged-in role.
**Response:** `{"id": 1, "email": "...", "role": "owner", "display_name": "..."}`

## Projects

### POST /projects
Create a new project. Creates the first task (Project Intake, stage 1) and
auto-advances it.
**Auth:** owner or editor.
**Body:**
```json
{
  "name": "My YouTube Essay",
  "type": "youtube_essay",
  "target_duration": 600,
  "aspect_ratio": "16:9",
  "frame_rate": 30,
  "resolution": "1920x1080"
}
```
**Response:** 201 with the project (id, name, slug, type, status, ...).

### GET /projects
List projects, optionally filtered by status.
**Auth:** owner, editor, or viewer.
**Query:** `?status_filter=CREATED` (optional)
**Response:** array of projects.

### GET /projects/{id}
Get a project with its full task graph.
**Auth:** owner, editor, or viewer.
**Response:** project + `tasks` array (each task: id, stage, stage_name, agent_id, status, retry_count, cost_usd, error, heartbeat_at).

### POST /projects/{id}/advance
Advance the project's workflow. Transitions ready PENDING tasks to QUEUED.
**Auth:** owner or editor.
**Response:** `{"advanced": 1, "blocked": [], "waiting": []}`

## Approvals (owner-only)

### POST /approvals
Record an owner approval decision on an artifact version.
**Auth:** owner.
**Body:**
```json
{
  "project_id": "...",
  "approval_type": "editing_plan",
  "artifact_ref": "agent_outputs:42",
  "artifact_version": "v1",
  "decision": "APPROVE",
  "comments": "Looks great"
}
```
**Response:** 201 with the approval record.

### GET /approvals
List approvals, optionally filtered by project.
**Auth:** owner.
**Query:** `?project_id=...`

## Workers

Workers claim QUEUED tasks, run agents, and report results. Auth via
`X-Service-Token` or an editor JWT.

### GET /workers/claim?agent_id=A02
Claim the oldest QUEUED task for the given agent. Returns null if no work.
**Response:** `{"task_id": "...", "project_id": "...", "stage": 4, "stage_name": "FOOTAGE_ANALYSIS", "agent_id": "A02", "input_version": "v1"}`

### POST /workers/{task_id}/heartbeat
Update a RUNNING task's heartbeat. Returns 409 if the task is not RUNNING.
**Response:** `{"ok": true}`

### POST /workers/{task_id}/complete
Run the agent for this task and commit its output. The backend calls the
agent (synthetic in Phase 2; real in Phase 3), validates the output against
the agent's schema + the source-of-truth validator, and commits.
**Body:** `{"agent_id": "A02", "config_version": "0.1.0", "input_version": "v1"}`
**Response:** `{"task_id": "...", "status": "SUCCEEDED", "output_id": 42}`
**Errors:** 422 if the agent's output fails validation.

### POST /workers/{task_id}/fail
Record a task failure. The engine retries with backoff or moves to FAILED.
**Body:** `{"error_type": "agent_error", "message": "...", "agent_id": "A02"}`
**Response:** `{"task_id": "...", "status": "QUEUED"|"FAILED"|"NEEDS_REVIEW", "retry_count": 2}`

## Agent configs

### GET /agents
List active agent configurations.
**Auth:** any role.
**Response:** array of `{id, agent_id, version, model_id, schema_version, max_tokens, temperature, is_active}`.

## Errors (append-only log)

### GET /errors
List recent errors, optionally filtered by project.
**Auth:** any role.
**Query:** `?project_id=...`
**Response:** array of `{id, project_id, task_id, error_type, message, retry_count, created_at}`.

## Events (append-only audit log)

### GET /events
List recent events, optionally filtered by project.
**Auth:** any role.
**Query:** `?project_id=...`
**Response:** array of `{id, project_id, task_id, event_type, from_state, to_state, by, reason, created_at}`.

## Controller (editing workstation — Phase 3)

### GET /controller/heartbeat
The Resolve Controller polls this to confirm the backend is reachable and
to learn whether the on-station Resolve API has been verified.
**Auth:** `X-Service-Token` header.
**Response:** `{"ok": true, "resolve_api_verified": false}` (Phase 2: always false).

## Status codes

- 200 OK
- 201 Created
- 204 No Content
- 400 Bad Request (validation error)
- 401 Unauthorized (missing/invalid token)
- 403 Forbidden (role not allowed)
- 404 Not Found
- 409 Conflict (state mismatch, e.g. completing a non-RUNNING task)
- 422 Unprocessable Entity (agent output failed validation)

## OpenAPI

The full OpenAPI spec is available at `GET /openapi.json` and an interactive
docs UI at `GET /docs` when the backend is running.
