# NEXT DEVELOPMENT SEQUENCE

**Date:** 2026-12-04
**Based on:** `CRITICAL_GAPS.md` + `ACTUAL_WORKFLOW_TRACE.md` + `FEATURE_IMPLEMENTATION_MATRIX.md`

---

## Priority levels
- **P0:** Blocks any real deployment. Must fix first.
- **P1:** Needed for production functionality. Fix after P0.
- **P2:** Improves robustness. Fix when convenient.
- **P3:** Nice-to-have. Defer.

---

## P0-1: Fix `_build_agent_input` to pass ALL upstream data to A04–A11

**Gap:** GAP-1 in `CRITICAL_GAPS.md`
**Problem:** The worker's `_build_agent_input()` only passes `media_inventory` + `editing_plan`. Agents A04–A11 don't receive `rights_report`, `render_file_path`, `thumbnails`, `seo_package`, etc.
**Fix:** Extend the upstream scan to map every stage's output to the expected input key:
```
footage_analysis → media_inventory
editing_plan → editing_plan
color → color_plan
fusion → fusion_plan
audio → audio_plan
final_rights_review → rights_report
thumbnail → thumbnails
seo → seo_package
```
Also pass `render_file_path` from the latest Render row.
**Effort:** 4 hours.
**Files:** `backend/app/routers/workers.py`
**Test:** Add a test that calls `POST /workers/{id}/complete` for each stage and verifies the agent received the expected upstream data.

## P0-2: Fix the Dramatiq worker command in docker-compose.yml

**Gap:** GAP-2 in `CRITICAL_GAPS.md`
**Problem:** `dramatiq app.agents.synthetic` finds zero actors and exits.
**Fix:** Replace with a Python polling script:
```python
# scripts/worker_loop.py
while True:
    for agent_id in ["A01","A02","A03","A04","A05","A06","A07","A08","A09","A10","A11"]:
        resp = requests.get(f"{BACKEND_URL}/workers/claim?agent_id={agent_id}", headers=...)
        if resp.json():
            task = resp.json()
            requests.post(f"{BACKEND_URL}/workers/{task['task_id']}/complete", json={"agent_id": agent_id, ...}, headers=...)
    time.sleep(2)
```
Update `docker-compose.yml`: `command: python -m scripts.worker_loop`
**Effort:** 2 hours.
**Files:** `backend/scripts/worker_loop.py`, `docker-compose.yml`

## P0-3: Verify the frontend builds

**Gap:** GAP-4 in `CRITICAL_GAPS.md`
**Problem:** The frontend has never been compiled. TypeScript errors may exist.
**Fix:** Run `npm install && npm run build && npm run lint` in `frontend/`. Fix any errors.
**Effort:** 4 hours.
**Files:** `frontend/`

---

## P1-1: Implement the platform publishing adapters (YouTube/Facebook/Instagram)

**Gap:** GAP-3 in `CRITICAL_GAPS.md`
**Problem:** All three adapters are stubs.
**Fix:** Implement real upload logic using:
- YouTube: `google-api-python-client` (resumable upload + metadata + thumbnail).
- Facebook: Graph API (page video upload via `requests`).
- Instagram: Graph API (business account reel/feed via `requests`).
**Effort:** 3 days (1 per platform + testing).
**Files:** `publisher_worker/worker/platforms.py`
**Test:** Mock the platform APIs with `responses` or `httpx` mocking.

## P1-2: Run the Resolve Controller probe on-station

**Gap:** GAP-5 in `CRITICAL_GAPS.md`
**Problem:** The controller has never been run against a real Resolve install.
**Fix:** Follow `docs/RESOLVE_INTEGRATION.md` on the editing workstation.
**Effort:** 1 day (on-station).
**Files:** `resolve_controller/probe/verify_api.py`

## P1-3: Add render-status polling to the production render dispatcher

**Gap:** GAP-6 in `CRITICAL_GAPS.md`
**Problem:** The dispatcher enqueues render commands but doesn't poll for completion.
**Fix:** After enqueuing `render_add_job` + `render_start`, poll `render_status` until `IsRenderingInProgress()` returns False. Then extract the output file path + ffprobe metadata.
**Effort:** 4 hours.
**Files:** `backend/app/render/dispatcher.py`

---

## P2-1: Add rate limiting

**Gap:** GAP-7 in `CRITICAL_GAPS.md`
**Fix:** Add `slowapi` middleware for per-IP limits on `/auth/login` + per-token limits on controller/worker endpoints.
**Effort:** 2 hours.
**Files:** `backend/app/main.py`

## P2-2: Wire proxy preview to the dashboard

**Gap:** GAP-9 in `CRITICAL_GAPS.md`
**Fix:** Add `GET /projects/{id}/proxy?stage=timeline` endpoint + `<video>` element on the Timeline page.
**Effort:** 2 hours.
**Files:** `backend/app/routers/projects.py`, `frontend/app/projects/[id]/page.tsx`

## P2-3: Test with PostgreSQL (not just SQLite)

**Fix:** Add a CI job that runs the test suite against a real PostgreSQL 16 container. Verify JSONB queries, enum constraints, and concurrent transactions.
**Effort:** 4 hours.
**Files:** CI config + `conftest.py`

---

## P3-1: Add `shots` and `media_files` tables (if needed for scale)

**Gap:** GAP-8
**Fix:** Create the tables only if the single-owner schema proves insufficient for querying.
**Effort:** 4 hours.

## P3-2: Remove the Dramatiq dependency

**Fix:** Remove `dramatiq[redis]` from `pyproject.toml` (the worker is HTTP-based, not queue-based).
**Effort:** 30 minutes.
**Files:** `backend/pyproject.toml`

---

## Recommended sequence

1. **P0-1** (fix `_build_agent_input`) — 4h
2. **P0-2** (fix worker command) — 2h
3. **P0-3** (verify frontend build) — 4h
4. **P1-2** (Resolve probe on-station) — 1d (parallel)
5. **P1-3** (render polling) — 4h
6. **P1-1** (platform adapters) — 3d
7. **P2-1** (rate limiting) — 2h
8. **P2-2** (proxy preview) — 2h
9. **P2-3** (PostgreSQL testing) — 4h
10. **P3-2** (remove Dramatiq dep) — 30m

**Total estimated effort:** ~5 days for P0+P1, ~1.5 days for P2, ~30m for P3.
