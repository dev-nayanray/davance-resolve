# CRITICAL GAPS

**Date:** 2026-12-04
**Sorted by severity. Each gap includes the requirement, the current state, the impact, and the recommended fix.**

---

## GAP-1: `_build_agent_input` does not pass upstream data to A04–A11

**Severity:** CRITICAL
**Category:** Disconnected component

### Requirement
Each agent must receive the outputs of its upstream stages as input. A04 needs `media_inventory` + `editing_plan`; A06 needs `rights_report`; A07 needs `rights_report`; A09 needs `editing_plan`; A10 needs `editing_plan`; A11 needs `thumbnails`, `seo_package`, `render_file_path`, `rights_report`.

### Current state
`routers/workers.py:_build_agent_input()` only passes:
- `brief` (always)
- `files` (for A02)
- `assets` (for A08)
- `media_inventory` (from FOOTAGE_ANALYSIS)
- `editing_plan` (from EDITING_PLAN)

It does NOT pass: `rights_report`, `render_file_path`, `thumbnails`, `seo_package`, `color_plan`, `fusion_plan`, `audio_plan`.

### Impact
In the real worker flow (HTTP-based), agents A04–A11 receive incomplete data. The e2e harness works because it passes data manually. Tests pass because they construct inputs explicitly. But a real deployment via `POST /workers/{id}/complete` would produce empty/partial agent outputs for stages 8–24.

### Fix
Extend `_build_agent_input` to pass ALL upstream agent outputs by stage name, not just `footage_analysis` and `editing_plan`. Map each stage's output to the expected input key:
- `color` → `color_plan`
- `fusion` → `fusion_plan`
- `audio` → `audio_plan`
- `final_rights_review` → `rights_report`
- `render` → `render_file_path` (from the Render row)
- `thumbnail` → `thumbnails`
- `seo` → `seo_package`
- `social_publishing_package` → `platform_packages`

**Priority:** P0 — must fix before any real deployment.
**Effort:** ~4 hours.

---

## GAP-2: Dramatiq worker command is disconnected from the implementation

**Severity:** CRITICAL
**Category:** Disconnected component

### Requirement
The `docker-compose.yml` worker service must process tasks from the queue.

### Current state
`docker-compose.yml` line 78: `command: dramatiq app.agents.synthetic`
`app/agents/synthetic.py` has NO `@dramatiq.actor` decorators. Dramatiq will find zero actors and exit immediately.

The actual worker mechanism is HTTP-based REST polling (`GET /workers/claim` → `POST /workers/{id}/complete`). No Dramatiq actors exist.

### Impact
In a Docker Compose deployment, the `worker` service does nothing. Tasks stay QUEUED forever.

### Fix
Option A (recommended): Replace the Dramatiq command with a Python script that polls `/workers/claim` in a loop. ~2 hours.
Option B: Add Dramatiq actors to `app/agents/synthetic.py` that wrap the REST claim/complete/fail calls. ~4 hours.
Option C: Remove the Dramatiq dependency entirely; use a simple polling loop. ~2 hours.

**Priority:** P0 — must fix before any real deployment.
**Effort:** 2–4 hours.

---

## GAP-3: Platform publishing adapters are stubs

**Severity:** HIGH
**Category:** Stub

### Requirement
YouTube, Facebook, Instagram upload via their respective APIs.

### Current state
All three `publish_to_*` functions in `publisher_worker/worker/platforms.py` return `error: 'platform-API-not-configured'` even when credentials are present. The real upload logic is not implemented.

### Impact
Auto-publishing to YouTube/Facebook/Instagram is not possible. Manual delivery (zip download) is the only working path.

### Fix
Implement the three platform adapters using their respective SDKs/APIs:
- YouTube: Google API Python client (resumable upload + metadata + thumbnail).
- Facebook: Graph API (page video upload).
- Instagram: Graph API (business account reel/feed).

**Priority:** P1 — needed for auto-publishing. Manual delivery is the fallback.
**Effort:** ~3 days (1 per platform + testing).

---

## GAP-4: Frontend has never been built

**Severity:** HIGH
**Category:** Unverified

### Requirement
A working Next.js dashboard that connects to the backend.

### Current state
The frontend source files exist (9 pages, API client, components) but have never been compiled. There is no `package-lock.json`, no `node_modules`, no `.next` build directory. TypeScript type-checking and build have never been run.

### Impact
The dashboard is unverified. There may be TypeScript errors, missing imports, or runtime issues that only surface during `npm run build`.

### Fix
Run `npm install && npm run build && npm run lint` in the frontend directory. Fix any errors.

**Priority:** P1 — must verify before deployment.
**Effort:** ~4 hours (install, build, fix errors).

---

## GAP-5: Resolve Controller never verified on-station

**Severity:** HIGH
**Category:** Unverified

### Requirement
The Resolve Controller probe runs on the editing workstation and produces `RESOLVE_API_VERIFIED.json`. The controller connects to Resolve and executes commands.

### Current state
The probe script, adapter, and polling service are code-complete. The probe has never been run on a machine with DaVinci Resolve Studio 20 installed. `RESOLVE_API_VERIFIED.json` does not exist.

### Impact
Stages 7 (RESOLVE_TIMELINE) and 15 (RENDER) cannot work in production. The adapter stays in stub mode.

### Fix
Run the probe on the editing workstation (per `docs/RESOLVE_INTEGRATION.md`).

**Priority:** P1 — blocks Gate A/B/C.
**Effort:** ~1 day (on-station).

---

## GAP-6: Render dispatcher production path doesn't poll for results

**Severity:** MEDIUM
**Category:** Partially implemented

### Requirement
In production, the render dispatcher enqueues `render_add_job` + `render_start` to the Resolve Controller and polls `render_status` until done.

### Current state
The dispatcher enqueues the commands but does NOT poll. It creates a `MockRenderResult` with empty sha256/size and immediately creates the Render row. The actual render completion is never checked.

### Impact
In production, the Render row would have empty metadata until post-render QC runs. The workflow could advance to post-render QC before the render is actually complete.

### Fix
Add an async poll loop after enqueuing the render commands. Poll `ResolveControllerClient.get_result()` until the render finishes (or times out).

**Priority:** P2 — needed for production renders.
**Effort:** ~4 hours.

---

## GAP-7: Rate limiting not implemented

**Severity:** MEDIUM
**Category:** Missing

### Requirement
API endpoints should have rate limiting to prevent abuse.

### Current state
No rate limiting on any endpoint. The auth endpoints (`/auth/login`) are especially vulnerable.

### Fix
Add `slowapi` or a Redis-backed middleware for per-IP + per-token rate limits.

**Priority:** P2 — needed before public deployment.
**Effort:** ~2 hours.

---

## GAP-8: `shots` and `media_files` tables not separate

**Severity:** LOW
**Category:** Design decision (not a bug)

### Requirement
The proposal (section 5) calls for separate `shots` and `media_files` tables.

### Current state
Shot data is stored in A02's `agent_outputs.output_json` (JSONB). Media metadata is in `project_assets.metadata_json` (JSONB).

### Impact
Querying shots across projects requires JSONB extraction instead of a simple SQL join. For the current scale (single-owner), this is acceptable.

### Fix
Not needed unless multi-tenant or large-scale querying is required.

**Priority:** P3 — defer.
**Effort:** N/A.

---

## GAP-9: Proxy preview not wired to dashboard

**Severity:** LOW
**Category:** Partially implemented

### Requirement
The owner can preview a 720p proxy in the browser after timeline/color/audio stages.

### Current state
The `render_proxy` controller command exists and is tested (ffmpeg produces a 720p .mp4). The backend has no endpoint to serve the proxy. The dashboard has no `<video>` player.

### Fix
Add a `GET /projects/{id}/proxy?stage=timeline` endpoint + a `<video>` element on the Timeline/Approvals pages.

**Priority:** P3.
**Effort:** ~2 hours.
