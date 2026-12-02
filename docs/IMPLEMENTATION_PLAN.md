# IMPLEMENTATION PLAN — Davance Resolve with AI Assistant

**Phase:** 1 of 7 (Existing System Audit)
**Date:** 2026-12-02
**Status:** COMPLETE — awaiting owner approval before Phase 2
**Scope:** A concrete, phase-by-phase implementation plan with exit criteria, deliverables, risks, and prerequisites. No code is written in this phase.

---

## 1. Plan summary

| Phase | Title | Weeks (est.) | Exit criterion |
|---|---|---|---|
| 1 | Audit and Setup | 1–2 | This document set approved by owner. |
| 2 | Core Engine, Database, Tasks, Approvals | 5–6 | Workflow engine runs end-to-end on a synthetic no-Resolve project; dashboard can show tasks and approve them. |
| 3 | Media Intake, Analysis, Editing Plan, Resolve Timeline MVP | 5–6 | **Gate A**: raw footage produces an approved editing plan and a correct Resolve timeline. |
| 4 | Color, Fusion, Audio, Rights, QC | 4–5 | A real project passes pre-render QC with rights CLEARED and audio within loudness targets. |
| 5 | Render, Export, Delivery | 3–4 | **Gate B**: a real project renders, passes post-render QC, receives owner approval, produces a complete delivery report. |
| 6 | Thumbnail, SEO, Social Publishing | 3–4 | A09 produces 3 thumbnails; A10 produces a source-cited SEO package; A11 produces platform packages and (optionally) publishes via PublisherWorker or manual delivery. |
| 7 | Final Testing and Production Readiness | 3–4 | **Gate C**: 3 real projects complete; failure drills recover without lost state. |
| | **Total** | **~24–31** | Owner estimate: ~26 weeks for one FT developer. |

This matches the new prompt's roadmap ("approximately 26 weeks for one full-time developer, subject to audit findings") and adds explicit Gate A/B/C acceptance tests.

**Hard rule:** the next phase does not start until the current phase passes its exit criterion and the owner approves.

---

## 2. Phase 1 — Audit and Setup (current phase)

### 2.1 Deliverables
- `EXISTING_SYSTEM_AUDIT.md`
- `AGENT_INVENTORY.md`
- `INTEGRATION_REPORT.md`
- `IMPLEMENTATION_PLAN.md` (this file)

### 2.2 Exit criterion
Owner reviews the four documents and approves (or requests changes). No code is written until approval.

### 2.3 Status: COMPLETE (this document set is the deliverable).

---

## 3. Phase 2 — Core Engine, Database, Tasks, Approvals

**Goal:** Build the deterministic workflow engine, the database, the task queue, the auth/RBAC layer, the shared agent framework, and the dashboard shell — without any Resolve, media, or AI provider integration yet. Synthetic "no-op" agents are used to prove the engine.

### 3.1 Tasks
1. Initialize the repo structure (Section 9).
2. `docker-compose.yml` with Postgres 16 + Redis 7.
3. Install Phase 2 Python deps: `sqlalchemy>=2`, `alembic`, `psycopg[binary]`, `dramatiq[redis]` (or celery + redis-py), `argon2-cffi` (already), `pyjwt` (already). No `whisper`/`pyscenedetect`/`imagehash` yet — those are Phase 3.
4. SQLAlchemy 2 models for the 11 tables (see `INTEGRATION_REPORT.md` §4).
5. Alembic initial migration creating all 11 tables + indexes + constraints.
6. FastAPI app skeleton: `/health`, `/auth/login`, `/auth/refresh`, `/projects`, `/projects/{id}`, `/projects/{id}/timeline`, `/approvals`, `/agents`, `/errors`, `/controller/poll`, `/controller/heartbeat`.
7. Auth: JWT (HttpOnly cookie) + argon2 password hashing + 4 roles + per-route RBAC.
8. Workflow engine: deterministic `advance(project_id)`; the 21-stage pipeline as a Python state machine; idempotency keys; retry with exponential backoff; worker heartbeats; dead-letter; SUPERSEDED cascade; the 7 approval gates enforced at the DB layer.
9. Dramatiq (or Celery) worker process; one queue per stage group; atomic dispatch.
10. Reaper process for zombie workers (heartbeat > 90s).
11. Shared agent framework: `BaseAgent`, `AgentConfig`, `AgentOutput` Pydantic v2 models; validator; retry wrapper; cost tracker; source-of-truth enforcer.
12. 11 "synthetic" agent configurations: each returns a deterministic stub output that passes its schema. Used to prove the engine end-to-end without Resolve / FFmpeg / LLM.
13. Next.js scaffold + Tailwind + 9 pages (Projects / New Project / Timeline / Approval Inbox / Assets & Rights / QC Reports / Publishing / Agent Settings / Errors). Wire each page to the backend; use the synthetic agents to drive real data.
14. HTTPS in dev via Caddy (or Next.js dev server reverse proxy).
15. pytest suite: engine tests, RBAC tests, approval-gate tests, idempotency tests, SUPERSEDED-cascade tests, dead-letter tests, reaper tests. Coverage target: ≥80% for `workflow/`, `auth/`, `db/`.
16. Frontend tests: Playwright for the 9 pages; lint + type-check.
17. Documentation: `README.md`, `ARCHITECTURE.md`, `API_DOCUMENTATION.md`, `WORKFLOW_DOCUMENTATION.md`, `TESTING.md`, `CHANGELOG.md`.

### 3.2 Exit criterion
- `docker compose up` starts Postgres + Redis + backend + workers + frontend.
- A synthetic project can be created in the dashboard, run through all 21 stages using synthetic agents, hit every approval gate, get approved by an Owner-role user, and reach `COMPLETED` with no manual intervention.
- Re-running the same project with the same idempotency key returns the existing results (no duplicate work).
- Killing a worker mid-task leaves a zombie; the reaper re-queues it; the project reaches `COMPLETED`.
- All pytest tests pass; coverage ≥80% on `workflow/`, `auth/`, `db/`.
- Frontend Playwright tests pass; lint + type-check pass.
- Owner approves Phase 2 sign-off (including the Dramatiq vs Celery decision and the LLM provider/model choice).

### 3.3 Prerequisites
- Owner confirms Dramatiq vs Celery.
- Owner confirms LLM provider + model + provides the API key (or agrees to start with a mock provider in Phase 2 and switch in Phase 3).
- Owner confirms whether to use the platform-managed `DATABASE_URL` or a project-owned Postgres in Docker Compose (recommendation: project-owned Postgres).

### 3.4 Risks
- Over-engineering the engine before the real agents exist. **Mitigation**: synthetic agents are intentionally trivial; the engine is exercised by real workflow scenarios.
- The shared agent framework's source-of-truth enforcer is too strict and rejects valid outputs. **Mitigation**: Phase 2 builds the enforcer; Phase 3 tunes it with real FFprobe/Whisper data.

---

## 4. Phase 3 — Media Intake, Analysis, Editing Plan, Resolve Timeline MVP

**Goal:** Reach **Gate A** — raw footage produces an approved editing plan and a correct Resolve timeline.

### 4.1 Tasks
1. **Resolve verification sub-task (BLOCKING for the rest of Phase 3)** — on the editing workstation:
   - Owner (or developer with owner's permission) runs the probe script.
   - Probe imports `DaVinciResolveScript`, prints the version, lists methods on `Resolve`/`ProjectManager`/`Project`/`MediaPool`/`Timeline`/`Gallery`.
   - Probe creates a test project, imports one test clip, creates a 1-clip timeline, adds a marker, exports a `.drp` to `14_Archive`, deletes the test project (manually — delete is NOT in our allow-list).
   - Probe writes `RESOLVE_API_VERIFIED.json` with the verified method names + return contracts.
2. Resolve Controller scaffold (on the editing workstation):
   - Polls the backend over HTTPS with a service token.
   - Allow-list generated from `RESOLVE_API_VERIFIED.json`.
   - Every command returns `Result{ok, value, error, method, version, duration_ms}`.
   - `.drp` backup before every critical op; project identity verification.
   - Stub mode (returns `ok=False, error='resolve-api-not-verified'`) until the JSON file exists.
3. Install Phase 3 Python deps: `pyscenedetect`, `faster-whisper` (or `openai-whisper`), `imagehash`. `ffmpeg-python`, `opencv-python-headless`, `librosa`, `pyloudnorm`, `pillow` already installed.
4. Media Engine:
   - `Media.scan_folder(project_root)` → walks `02_Raw_Footage`, `03_Audio`, `04_Images`, `05_Stock_Media`; populates `project_assets` with `sha256`, `size`, `mime`, `ffprobe` metadata (jsonb).
   - `Media.generate_proxies(asset)` → 720p H.264 proxy + mono AAC audio to `08_Proxy_Media`.
   - `Media.extract_frames(asset, times)` → low-res JPEG frames to `06_AI_Assets` for vision input.
   - `Media.compute_phash(asset)` → pHash for duplicate detection.
   - Originals chmod 0444 at intake.
5. `00_project.json` manifest writer; updated on every rights-state change.
6. A02 (Footage Analysis) real implementation:
   - FFprobe metadata + PySceneDetect scene cuts + pHash duplicates + Whisper transcript (on proxies, cached).
   - Output schema with per-field `source` enum; validator rejects missing sources.
7. A03 (Editing & Storytelling) real implementation:
   - Reads A02 output (versioned) + project brief.
   - Produces editing blueprint with per-shot ID + timecode provenance.
   - Owner approval gate (workflow stage 6).
8. A08 (Copyright & Rights) real implementation (early — used at Rights Intake stage 3):
   - Reads asset registry + `12_License_Evidence`.
   - Sets `project_assets.rights_state`; CLEARED requires evidence pointer + recognized license.
9. OTIO exporter: A03 editing blueprint → OpenTimelineIO (`.otio`) file in `07_Resolve_Project`.
10. Resolve Controller: import OTIO into Resolve (verified on-station); create timeline; verify clip count + total duration against the blueprint; report `Result`.
11. Dashboard: Assets & Rights page wired to real `project_assets`; Timeline page wired to real task graph; Approval Inbox wired to the editing-plan gate.
12. pytest + integration tests:
    - End-to-end on a sample project (synthetic raw footage, e.g. 3 short clips): intake → A02 → A03 → owner approval → Resolve timeline. Assert: timeline clip count == blueprint shot count; timeline duration == blueprint duration (±1 frame).
    - Resolve disconnect test: stop Resolve mid-import; controller reports `ok=False`; task moves to FAILED; retry resumes.
    - Missing-media test: delete a clip from `02_Raw_Footage` after intake (simulated by chmod 0000); workflow pauses at the Resolve Timeline stage with `BLOCKED`.

### 4.2 Exit criterion — **Gate A**
- A real project with real raw footage produces an approved editing plan (owner clicks APPROVE in the Approval Inbox).
- The Resolve Controller, on the editing workstation, creates a Resolve timeline that matches the approved plan (clip count + duration verified).
- The Resolve project is saved and a `.drp` backup exists in `14_Archive`.
- All Phase 3 tests pass; the owner approves Gate A sign-off.

### 4.3 Prerequisites
- Owner provides on the editing workstation: Resolve version, OS, Python version, scripting paths, env vars, and permission to run the probe script.
- Owner provides a real raw-footage test project (3–10 short clips; 1–5 minutes total).
- The LLM provider chosen in Phase 2 is configured and reachable.

### 4.4 Risks
- Resolve API methods do not match the public docs (silent `False`/`None`). **Mitigation**: probe script verifies before allow-list generation.
- OTIO import is not supported on the installed version. **Mitigation**: fallback to FCPXML or to `CreateTimelineFromClips` clip-by-clip.
- Whisper is slow on long footage. **Mitigation**: run on proxies (720p, mono); cache transcripts; configurable max duration.
- Editing workstation cannot reach the backend over HTTPS. **Mitigation**: confirm network path before Phase 3 begins; if blocked, the controller can be configured to use a relay.

---

## 5. Phase 4 — Color, Fusion, Audio, Rights, QC

**Goal:** A real project passes pre-render QC with rights CLEARED and audio within loudness targets, ready for render.

### 5.1 Tasks
1. A04 (Color Grading) real implementation: reads A02 + A03, samples frames with FFmpeg, produces a color plan with LUT references; test-only Resolve application in a test project; owner approval before live project.
2. A05 (Fusion & Motion Graphics) real implementation: designs Fusion compositions; verifies templates on-station in a test project; produces a Fusion plan.
3. A06 (Audio & Sound Design) real implementation: librosa + pyloudnorm audio analysis; produces a mix plan; A08 interlock for licensed audio; owner approval before final mix.
4. A08 (Copyright) Final Rights Review (workflow stage 11): every asset used in the timeline must be CLEARED or CLEARED_WITH_ATTRIBUTION; PENDING/BLOCKED blocks render.
5. A07 (QC) pre-render QC: timeline-level checks (resolution, frame rate, aspect ratio, missing media, audio track presence); produces a pre-render QC report.
6. Resolve Controller: apply color plan (test-only → owner approval → live); insert Fusion templates (test-only → owner approval → live); apply audio mix (test-only → owner approval → live). One command at a time; `.drp` backup before each.
7. Dashboard: QC Reports page wired to real QC reports; Approval Inbox extended for the color/audio/rights gates.
8. Tests:
    - A real project runs A04/A05/A06 in parallel (the engine parallelizes when dependencies allow).
    - BLOCKED asset → workflow pauses at Final Rights Review; owner replaces asset → workflow resumes.
    - Audio loudness out of target → A06 returns WARN; owner can approve-with-warnings or request changes.

### 5.2 Exit criterion
- A real project has an approved color plan, Fusion plan, and audio plan (owner approves each in the Approval Inbox).
- A08 Final Rights Review passes (every asset CLEARED or CLEARED_WITH_ATTRIBUTION).
- A07 pre-render QC passes (PASS or PASS_WITH_WARNINGS).
- The Resolve project on the editing workstation reflects all approved changes; a `.drp` backup exists.
- Owner approves Phase 4 sign-off.

### 5.3 Prerequisites
- Editing workstation reachable; `RESOLVE_API_VERIFIED.json` covers the color/Fusion/audio methods used.
- Owner provides brand assets (logo, fonts, intro/outro) in `04_Images`.
- Owner provides or approves licensed music/SFX in `05_Stock_Media` with evidence in `12_License_Evidence`.

### 5.4 Risks
- Resolve color/Fusion/audio methods not in the verified allow-list. **Mitigation**: each Phase 4 op is preceded by an on-station verification mini-task; if a method is missing, the operation becomes manual-assisted (the controller stages the change in a test project and the owner applies it via the Resolve UI).
- Licensed audio is PENDING. **Mitigation**: A08 blocks render; owner replaces or supplies evidence; workflow resumes.

---

## 6. Phase 5 — Render, Export, Delivery

**Goal:** **Gate B** — a real project renders, passes post-render QC, receives owner approval, and produces a complete delivery report.

### 6.1 Tasks
1. Render pipeline:
   - Configurable presets: `youtube_16x9`, `shorts_9x16`, `master`.
   - Versioned filenames: `{project-slug}_v{NN}_{preset}.mp4` in `09_Exports`.
   - Resolve Controller `AddRenderJob` + `StartRendering` + `GetRenderJobStatus` (all verified on-station).
   - Post-render: validate file exists, non-zero size, FFprobe readable, sha256 recorded in `renders`.
2. A07 post-render QC on the rendered file:
   - Resolution, frame rate, aspect ratio vs. expected.
   - Black frames (`ffmpeg blackdetect`), freeze frames (`ffmpeg freezedetect`).
   - Audio sync (compare audio duration to video duration; tolerance ±1 frame).
   - Loudness + true peak (pyloudnorm on the rendered file).
   - Corrupt-file detection (FFmpeg decode test).
   - Render completion (frame sampling: first/middle/last frames non-zero).
   - File checksum (sha256).
   - Produces a post-render QC report.
3. QC FAIL → correction task for the responsible agent (A03/A04/A05/A06 or Resolve Controller). After 2 failed correction rounds → NEEDS_REVIEW.
4. Owner Final Render Approval: the approval screen shows the exact `renders.version` and the post-render QC report. APPROVE / REQUEST_CHANGES / REJECT with comments.
5. Delivery report: a `13_Reports/delivery_{project-slug}_v{NN}.pdf` summarizing renders, QC, rights, and approval history.
6. Tests:
   - Render success → post-render QC PASS → owner approval → delivery report produced.
   - Render produces zero-frame HEVC (simulated): post-render QC FAIL → correction → re-render.
   - Resolve closed mid-render: controller detects `IsRenderingInProgress() == False` and the output file is incomplete → task FAILED; resume re-renders.

### 6.2 Exit criterion — **Gate B**
- A real project renders (at least the `youtube_16x9` preset).
- The rendered file passes post-render QC (PASS or PASS_WITH_WARNINGS).
- The owner approves Final Render Approval for that exact `renders.version`.
- A complete delivery report exists in `13_Reports`.
- Owner approves Gate B sign-off.

### 6.3 Prerequisites
- Editing workstation reachable; `RESOLVE_API_VERIFIED.json` covers the render methods.
- Owner confirms the YouTube 16:9 render preset settings (resolution, fps, codec, bitrate).

### 6.4 Risks
- `AddRenderJob()` zero-frame HEVC bug (publicly reported). **Mitigation**: post-render QC samples frames; renders with zero frames are rejected; consider ProRes master as a safer intermediate.
- Render fails partway. **Mitigation**: controller verifies `IsRenderingInProgress()` and output file size; partial renders are detected and rejected.

---

## 7. Phase 6 — Thumbnail, SEO, Social Publishing

**Goal:** A09 produces 3 thumbnails; A10 produces a source-cited SEO package; A11 produces platform packages and (optionally) publishes via PublisherWorker or manual delivery.

### 7.1 Tasks
1. A09 (Thumbnail & Visual Design) real implementation:
   - Reads A03 + brand assets + target platform.
   - Produces exactly 3 thumbnail variations in `10_Thumbnails` using the image-generation API + Pillow compositing.
   - Each variation: valid image file at the target aspect ratio; concept brief; text options; review report.
2. A10 (SEO & Content Optimization) real implementation:
   - Reads A03 + A07 (verified duration + chapters).
   - Produces titles, descriptions, tags, hashtags, chapters, keywords.
   - Every keyword row has a `source` field; unverified volumes labeled Estimated/Unverified with source citation.
   - Chapters reference real timecodes within the rendered file's duration.
3. A11 (Social Media & Distribution) real implementation:
   - Reads A09 + A10 + rendered file.
   - Produces per-platform packages (YouTube, Facebook, Instagram) in `11_SEO_Package`.
   - Manual-delivery package: zipped folder with video + thumbnail + metadata + README.
4. Approval gates:
   - **Package Approval** (workflow stage 18): owner picks one of the 3 thumbnails + reviews the SEO package + reviews the platform packages. APPROVE / REQUEST_CHANGES / REJECT.
   - **Publish Approval** (workflow stage 19): separate approval; only the owner can publish.
5. PublisherWorker (separate Docker Compose service):
   - Loads platform credentials from a secret mount at startup.
   - Consumes `publish` tasks only after Publish Approval is recorded.
   - Calls YouTube Data API / Facebook Graph / Instagram Graph.
   - Records `publications.publish_status` + `published_at`.
   - 3 retries with exponential backoff; then NEEDS_REVIEW.
6. Dashboard: Publishing page (per-platform package status + manual-delivery downloads + publish button gated by Publish Approval).
7. Tests:
   - A09 produces 3 valid thumbnails at the target aspect ratio.
   - A10 chapters reference real timecodes; keyword rows have sources; unverified volumes are labeled.
   - PublisherWorker happy path against the platform test/sandbox accounts (if available).
   - PublisherWorker with revoked credentials → 3 retries → NEEDS_REVIEW; manual delivery still works.

### 7.2 Exit criterion
- A09 produces 3 thumbnails; owner picks one in Package Approval.
- A10 produces a complete SEO package with source-cited keywords and verified chapter timecodes.
- A11 produces 3 platform packages + a manual-delivery package.
- Owner approves Package Approval and Publish Approval (or chooses manual delivery).
- If PublisherWorker is enabled: at least one platform publishes successfully.
- Owner approves Phase 6 sign-off.

### 7.3 Prerequisites
- Image-generation provider + model + API key configured.
- Platform API credentials configured (or owner confirms manual-delivery only for now).
- Owner confirms brand guidelines (typography, colors, logo placement).

### 7.4 Risks
- Image-generation API rate limits / quality. **Mitigation**: A09 batches 3 variations; manual fallback (designer creates thumbnails).
- Platform credentials not yet available. **Mitigation**: manual delivery satisfies Gate C without publishing.
- Instagram Graph API requires a linked Facebook page and a business account. **Mitigation**: documented in the manual-delivery README; Phase 6 ships Instagram as manual-delivery-only if credentials are unavailable.

---

## 8. Phase 7 — Final Testing and Production Readiness

**Goal:** **Gate C** — 3 real projects complete successfully; failure drills recover without lost state.

### 8.1 Tasks
1. Run 3 real projects end-to-end (different project types: e.g. a 5-min YouTube essay, a 60-sec Short, a 30-min documentary master).
2. Failure drills (one per project, at minimum):
   - Missing media: remove a clip after intake; workflow pauses at Resolve Timeline with BLOCKED; restore → resume.
   - NAS/storage failure: simulate by making `02_Raw_Footage` unreachable; workflow pauses with a clear error; restore → resume.
   - Resolve disconnect: stop Resolve mid-import; controller reports `ok=False`; task FAILED; retry resumes.
   - Resolve closed during render: controller detects incomplete render; task FAILED; resume re-renders.
   - API key revoked (LLM): agent returns provider error; retry 3x; NEEDS_REVIEW; owner rotates the key; resume.
   - Agent timeout: agent task exceeds its timeout; task FAILED; reaper re-queues; resume.
   - Render failure: render produces a corrupt file; post-render QC FAIL; correction task; re-render.
   - BLOCKED asset: a stock asset is PENDING; Final Rights Review blocks; owner replaces; resume.
   - QC failure: post-render QC FAIL (e.g. loudness out of target); correction task; re-render.
   - Owner rejection: owner REJECTs the editing plan; workflow returns to A03; A03 produces a new version; old downstream artifacts SUPERSEDED.
   - Restart and recovery: restart backend + workers mid-project; on restart, `advance(project_id)` resumes from the task graph.
3. Backup + restore: nightly `pg_dump` → restore to a fresh Postgres → all 3 projects' state is intact.
4. Performance: a single project from intake to delivery within a target wall-clock time (e.g. 4 hours including render time, depending on footage length).
5. Cost: per-project LLM + image-generation cost reported in the dashboard.
6. Documentation final review: `README`, `ARCHITECTURE`, `IMPLEMENTATION_PLAN`, `API_DOCUMENTATION`, `RESOLVE_INTEGRATION`, `WORKFLOW_DOCUMENTATION`, `TESTING`, `CHANGELOG`.
7. Owner production-readiness sign-off.

### 8.2 Exit criterion — **Gate C**
- 3 real projects complete end-to-end.
- Every failure drill recovers without lost state.
- Backup + restore is verified.
- Performance and cost are within target.
- Owner declares Production Ready.

### 8.3 Prerequisites
- All earlier phases pass their gates.
- 3 real projects' raw footage + brand assets + rights evidence available.

### 8.4 Risks
- Wall-clock time exceeds target. **Mitigation**: tune parallelization (A04/A05/A06 in parallel; A09/A10 in parallel); use faster-whisper; consider a GPU on the editing workstation for Whisper + image generation.
- Real projects surface API edge cases not seen with synthetic data. **Mitigation**: each failure drill is a learning opportunity; the allow-list and the source-of-truth enforcer are tuned based on real data.

---

## 9. Repository structure (proposed for Phase 2)

```
davance-resolve/
├── README.md
├── ARCHITECTURE.md
├── IMPLEMENTATION_PLAN.md           (this file, copied from download/)
├── API_DOCUMENTATION.md             (P2)
├── RESOLVE_INTEGRATION.md            (P3)
├── WORKFLOW_DOCUMENTATION.md         (P2)
├── TESTING.md                        (P2)
├── CHANGELOG.md                       (P2)
├── docker-compose.yml
├── .env.example
├── backend/
│   ├── pyproject.toml
│   ├── alembic/                       (migrations)
│   ├── app/
│   │   ├── main.py                    (FastAPI app)
│   │   ├── config.py
│   │   ├── auth/                      (JWT, RBAC, argon2)
│   │   ├── db/                        (SQLAlchemy models, session)
│   │   ├── workflow/                  (state machine, advance(), gates)
│   │   ├── agents/                    (BaseAgent, 11 agents, configs, schemas)
│   │   ├── media/                     (Media Engine: ffprobe, ffmpeg, scenedetect, phash, whisper, pyloudnorm)
│   │   ├── resolve/                   (backend-side Resolve Controller client + allow-list)
│   │   ├── publishing/                (PublisherWorker entry, platform adapters)
│   │   ├── routers/                   (FastAPI routes)
│   │   └── tests/
│   └── scripts/
├── resolve_controller/               (editing workstation package)
│   ├── pyproject.toml
│   ├── controller/
│   │   ├── main.py                    (polls backend over HTTPS)
│   │   ├── resolve_adapter.py         (wraps DaVinciResolveScript; allow-list)
│   │   ├── allow_list.py              (generated from RESOLVE_API_VERIFIED.json)
│   │   ├── backup.py                  (.drp backup before critical ops)
│   │   └── config.py
│   ├── probe/
│   │   └── verify_api.py              (produces RESOLVE_API_VERIFIED.json)
│   └── tests/
├── frontend/
│   ├── package.json
│   ├── tsconfig.json
│   ├── tailwind.config.ts
│   ├── next.config.ts
│   ├── app/                           (Next.js app router)
│   │   ├── projects/
│   │   ├── projects/new/
│   │   ├── projects/[id]/timeline/
│   │   ├── approvals/
│   │   ├── assets/
│   │   ├── qc/
│   │   ├── publishing/
│   │   ├── agents/
│   │   ├── errors/
│   │   └── layout.tsx
│   ├── components/
│   ├── lib/                           (API client, auth, types)
│   └── tests/                         (Playwright)
└── docs/
    ├── pdf/                           (original design PDF, archived)
    └── diagrams/                      (architecture diagrams)
```

The 14 project-content folders (01–14) are NOT inside this repo — they live on the editing workstation's project root and on the project's storage. The repo holds only the application code.

---

## 10. Testing strategy

### 10.1 Layers
- **Unit** (pytest): every workflow transition, every validator, every agent's schema, every Media Engine function (with sample clips in `tests/fixtures`).
- **Integration** (pytest + a real Postgres + Redis in a test docker-compose): the full workflow engine against a real DB; idempotency; SUPERSEDED cascade; reaper; dead-letter.
- **End-to-end** (pytest + Playwright): a synthetic project (Phase 2) and a real raw-footage project (Phase 3+) going through the dashboard.
- **Resolve integration** (pytest on the editing workstation): the controller's allow-list methods against a real Resolve project (test project; never the owner's live projects).
- **Failure drills** (manual + scripted): the 11 drills in Phase 7.

### 10.2 Coverage targets
- `workflow/`: ≥80% (it is the system's brain).
- `auth/`: ≥90% (security-critical).
- `db/`: ≥80% (constraints are tested via integration tests).
- `agents/`: ≥70% (each agent's schema + validator + retry wrapper).
- `media/`: ≥70% (with sample clips; some FFmpeg/Whisper paths are tested with mocks).
- `frontend/`: lint + type-check pass; Playwright covers the 9 pages.

### 10.3 CI (target for Phase 7)
- On push: lint + type-check + unit tests + integration tests.
- Nightly: end-to-end + a sample failure drill.
- Pre-release: the full Phase 7 drill suite.

---

## 11. Documentation deliverables (per the new prompt §16)

| Document | First phase | Owner |
|---|---|---|
| `README.md` | P2 | How to run the system locally and in production |
| `ARCHITECTURE.md` | P2 | The architecture diagram + component responsibilities |
| `IMPLEMENTATION_PLAN.md` | P1 (this file) | Phase-by-phase plan + gates |
| `API_DOCUMENTATION.md` | P2 | OpenAPI + per-route descriptions |
| `RESOLVE_INTEGRATION.md` | P3 | Controller contract + allow-list + UNKNOWNs + manual-assisted ops |
| `WORKFLOW_DOCUMENTATION.md` | P2 | 21 stages + states + gates + SUPERSEDED cascade |
| `TESTING.md` | P2 (updated each phase) | Layers + coverage + drills |
| `CHANGELOG.md` | P2 | Per-phase changes |

---

## 12. Acceptance gates summary

| Gate | Phase | Criterion |
|---|---|---|
| **A** | 3 | Raw footage produces an approved editing plan and a correct Resolve timeline. |
| **B** | 5 | A real project renders, passes QC, receives owner approval, produces a complete delivery report. |
| **C** | 7 | 3 real projects complete; failure drills recover without lost state. |

The system is **NOT** declared Production Ready until Gate C passes. No mock or unverified feature is ever marked complete.

---

## 13. Risks and UNKNOWNs (consolidated)

| # | Risk / UNKNOWN | Phase | Mitigation |
|---|---|---|---|
| R-01 | DaVinci Resolve API not verified on-station before Phase 3 commits. | 3 | Probe script produces `RESOLVE_API_VERIFIED.json`; controller stays in stub mode until then. |
| R-02 | Resolve silently returns `False`/`None`. | 3+ | Every controller call returns a `Result`; `ok=False` is not "done". |
| R-03 | `AddRenderJob()` zero-frame HEVC bug. | 5 | Post-render QC samples frames; consider ProRes master intermediate. |
| R-04 | Editing workstation cannot reach the backend over HTTPS. | 3 | Confirm network path before Phase 3; controller supports a relay if blocked. |
| R-05 | LLM provider not chosen. | 2 | Owner chooses at Phase 2 sign-off; Phase 2 can start with a mock provider. |
| R-06 | Platform API credentials not available. | 6 | Manual delivery is always available; satisfies Gate C without publishing. |
| R-07 | Image-generation API rate limits / quality. | 6 | A09 batches 3 variations; manual fallback. |
| R-08 | Whisper is slow on long footage. | 3 | Run on proxies (720p, mono); cache transcripts; configurable max duration. |
| R-09 | Original media accidentally modified/deleted. | 3+ | chmod 0444 at intake; no agent has write permission; controller has no delete command. |
| R-10 | Secrets leak via logs / agent outputs. | 2+ | Secrets in PublisherWorker + LLM client only; logging filters; validator rejects secret-shaped fields. |
| R-11 | Postgres data loss. | 2+ | Nightly `pg_dump` + WAL archiving + 30-day retention + tested restore in Phase 7. |
| R-12 | Two workers race on the same task. | 2 | Dramatiq atomic dispatch + DB row-level lock before state transition. |
| R-13 | Scope creep into creative automation (auto-mix, auto-Fusion). | 4 | Controller stays minimal; creative ops are test-only or manual-assisted; the LLM proposes, the owner disposes. |
| R-14 | Timeline estimate slips. | all | The 26-week estimate assumes a minimal controller and Phase 3 Resolve verification on-time; any delay in on-station verification pushes Phase 3+ by the same amount. |

---

## 14. Phase 2 prerequisites for owner approval

Before Phase 2 starts, the owner must approve or supply:
1. This Phase 1 document set.
2. The Dramatiq vs Celery choice for the task queue.
3. The LLM provider + model + API key (or agreement to start with a mock provider in Phase 2).
4. The choice between the platform-managed `DATABASE_URL` and a project-owned Postgres in Docker Compose (recommendation: project-owned Postgres).
5. Confirmation that the editing workstation will be available for the Phase 3 Resolve verification sub-task (date TBD).
6. Optional: 2FA on owner-role logins (default off).

Once the owner approves Phase 1 and the Phase 2 prerequisites, Phase 2 begins.

---

## 15. Phase 1 exit (this document)

- 7-phase roadmap with weeks, exit criteria, prerequisites, risks: **DONE**.
- Gate A/B/C acceptance criteria defined: **DONE**.
- Repository structure proposed: **DONE**.
- Testing strategy defined: **DONE**.
- Documentation deliverables listed: **DONE**.
- Risks and UNKNOWNs consolidated: **DONE**.
- Phase 2 prerequisites listed: **DONE**.
- No code written, no dependencies installed, no Resolve operations attempted: **DONE**.

**Phase 1 implementation plan is complete. Awaiting owner approval to proceed to Phase 2.**
