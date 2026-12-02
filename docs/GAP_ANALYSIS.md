# GAP ANALYSIS — Proposal Review vs Current Implementation

**Date:** 2026-12-02
**Status:** Awaiting owner approval before implementing the gaps.
**Scope:** Compare the owner's "Proposal Review & Development Plan (No n8n)" PDF against the 7-phase implementation already built and pushed to GitHub (commits up to `97c0ea8`).

---

## 1. What the Proposal Review is

The owner's new PDF is a **refined version of the original client spec** (the Bengali PDF). It identifies 12 gaps in the original spec and proposes fixes, then gives a revised architecture, pipeline, database schema, agent framework, Resolve capability matrix, dashboard spec, roadmap, and test plan.

This document checks each of the proposal's 12 fixes + the revised architecture against what I've already built, and identifies the REAL gaps that remain.

---

## 2. The proposal's 12 fixes — already implemented?

| # | Proposal's fix | Already built? | Evidence |
|---|---|---|---|
| 1 | Replace n8n with custom Python orchestrator | ✅ YES | Phase 2: `app/workflow/machine.py` — deterministic state machine, no n8n anywhere |
| 2 | Pick a distinct product name (not "Davance Resolve" — too close to "DaVinci Resolve" trademark) | ❌ NOT DONE | The repo + all docs still say "Davance Resolve". This is a branding decision the owner must make (open question Q1). |
| 3 | Rights check at asset intake AND as a final gate before render | ✅ YES | Stage 3 (RIGHTS_INTAKE) + Stage 11 (FINAL_RIGHTS_REVIEW self-gate) |
| 4 | Resolve capability matrix: API / file-based / manual-assisted | ⚠️ PARTIAL | `docs/RESOLVE_INTEGRATION.md` has a capability matrix but not the explicit 3-category structure the proposal wants. |
| 5 | Require DaVinci Resolve Studio 20 (external scripting needs Studio) | ✅ YES | `resolve_controller/README.md` + `docs/RESOLVE_INTEGRATION.md` both require Studio 20 |
| 6 | Project status + separate per-stage task records (not one linear status) | ✅ YES | `projects.status` (rollup) + `tasks` table (per-stage, 13 states) — Phase 2 |
| 7 | Add explicit "Approve final render" gate | ✅ YES | Stage 15 (FINAL_RENDER_APPROVAL) — Phase 2 |
| 8 | Changes route to the specific agent named in the feedback | ✅ YES | `record_approval(REQUEST_CHANGES)` → `_supersede_upstream` re-opens the specific upstream agent — Phase 2 |
| 9 | Split QC fail → fix task to owning agent; rights block → asset replacement | ✅ YES | A07 QC FAIL → correction task for the responsible agent; A08 rights block → separate asset-replacement path — Phases 4–5 |
| 10 | Web dashboard (owner interface) | ✅ YES | 9 Next.js pages: Projects, New Project, Timeline, Approvals, Assets & Rights, QC Reports, Publishing, Agents, Errors — Phases 2–6 |
| 11 | SEO agent uses a named keyword data source; rest marked unverified | ✅ YES | A10 marks all volumes as `source: "web_lookup"` + "Estimated — verify with a real keyword tool" — Phase 6 |
| 12 | Phases have durations, acceptance criteria, test footage, hardware spec | ✅ YES | `docs/IMPLEMENTATION_PLAN.md` (weeks, gates) + `docs/RUNBOOK.md` (hardware, test footage, acceptance criteria) — Phases 1 + 7 |

**Summary:** 10 of 12 fixes are already implemented. 1 is a branding decision (Q1). 1 is partial (the capability matrix structure).

---

## 3. The proposal's revised pipeline vs my 21-stage pipeline

The proposal's pipeline (section 4.1) has 18 stages; mine has 21. The structural differences:

| Proposal stage | My stage | Match? |
|---|---|---|
| intake | 1 PROJECT_INTAKE | ✅ |
| media_scan | 2 MEDIA_SCAN | ✅ |
| rights_intake | 3 RIGHTS_INTAKE | ✅ |
| footage_analysis | 4 FOOTAGE_ANALYSIS | ✅ |
| editing_plan (gate: editing_plan) | 5 EDITING_PLAN + 6 EDITING_PLAN_APPROVAL | ✅ (I split the gate into its own stage) |
| build_timeline (resolve) | 7 RESOLVE_TIMELINE | ✅ |
| color (gate: final_color) | 8 COLOR | ⚠️ **I don't have a `final_color` gate** |
| fusion | 9 FUSION | ✅ |
| audio (gate: final_audio) | 10 AUDIO | ⚠️ **I don't have a `final_audio` gate** |
| rights_final | 11 FINAL_RIGHTS_REVIEW | ✅ |
| qc_pre | 12 PRE_RENDER_QC | ✅ |
| render (resolve) | 13 RENDER | ✅ |
| qc_post (gate: final_export) | 14 POST_RENDER_QC + 15 FINAL_RENDER_APPROVAL | ✅ (I split the gate into its own stage) |
| thumbnail | 16 THUMBNAIL_SEO (A09 + A10 parallel) | ⚠️ **I combine thumbnail + SEO into one stage; proposal wants them separate** |
| seo | (part of 16) | ⚠️ see above |
| social (gate: final_package) | 17 SOCIAL_PUBLISHING_PACKAGE + 18 PACKAGE_APPROVAL | ✅ |
| publish (gate: publish) | 19 PUBLISH_APPROVAL + 20 PUBLISHING_OR_MANUAL | ✅ |
| delivery | 21 FINAL_DELIVERY | ✅ |

**Real structural gaps:**
1. **Missing `final_color` owner gate** — the proposal wants an explicit owner approval after color grading (before render). My pipeline runs COLOR → FUSION → AUDIO → FINAL_RIGHTS_REVIEW with no color-specific gate. The original client spec (section 11) lists "Final Color Grade" as an owner-approval item; the proposal makes it a gate.
2. **Missing `final_audio` owner gate** — same: the proposal wants an explicit owner approval after the audio mix. The original client spec (section 11) lists "Final Audio Mix" as an owner-approval item.
3. **Thumbnail + SEO as separate stages** — the proposal has `thumbnail` and `seo` as separate parallel stages; I combine them into one stage (16) with two agents. Functionally equivalent but the proposal wants them as separate named stages for clarity + independent re-runs.

---

## 4. The REAL implementation gaps (not already done)

### Gap A — Add `final_color` and `final_audio` owner approval gates
- **What:** Insert a `COLOR_APPROVAL` gate after stage 8 (COLOR) and an `AUDIO_APPROVAL` gate after stage 10 (AUDIO). These are owner gates (no agent); the owner must APPROVE before FUSION/FINAL_RIGHTS_REVIEW can proceed.
- **Why:** The original client spec (section 11) lists "Final Color Grade" and "Final Audio Mix" as owner-approval items. The proposal makes them explicit gates. Without them, color and audio run without an explicit owner sign-off before the render.
- **Where:** `app/workflow/stages.py` (add 2 stages → 23 total), `app/workflow/machine.py` (gate logic), `app/db/models.py` (ApprovalType enum), the dashboard Approvals page.
- **Effort:** ~1 day.

### Gap B — Split THUMBNAIL_SEO into separate THUMBNAIL and SEO stages
- **What:** Replace stage 16 (THUMBNAIL_SEO, A09+A10 parallel) with two separate stages: THUMBNAIL (A09) and SEO (A10), both depending on FINAL_RENDER_APPROVAL and running in parallel. SOCIAL_PUBLISHING_PACKAGE then depends on both.
- **Why:** The proposal wants them as separate named stages for clarity + so the owner can request changes to one without re-running the other.
- **Where:** `app/workflow/stages.py`, the e2e harness, tests.
- **Effort:** ~0.5 day.

### Gap C — Expand the Resolve capability matrix (API / file-based / manual-assisted)
- **What:** Restructure `docs/RESOLVE_INTEGRATION.md`'s capability table into the 3 explicit categories the proposal wants: API (fully automatable), file-based (done outside Resolve then imported), manual-assisted (agent writes markers + a checklist for the editor).
- **Why:** The proposal's section 7.1 explicitly documents which Resolve operations are API vs file-based vs manual-assisted. My current matrix lists commands but doesn't categorize them this way.
- **Where:** `docs/RESOLVE_INTEGRATION.md` + `resolve_controller/controller/adapter.py` (add file-based audio clean-up commands).
- **Effort:** ~0.5 day.

### Gap D — ffmpeg audio clean-up pipeline (file-based, before import)
- **What:** Add an ffmpeg-based audio clean-up step: `afftdn` (noise reduction) + `loudnorm` (loudness normalization) on COPIES in `03_Audio/processed/`, then import the processed files. This is the "file-based" path from the capability matrix.
- **Why:** The proposal's section 7.1 says "Audio clean-up, normalising → File-based: ffmpeg (afftdn, loudnorm) on copies in 03_Audio/processed, then import". My current A06 measures loudness but doesn't do the clean-up.
- **Where:** New `app/media/audio_cleanup.py` + a controller command `import_processed_audio` + A06's mix plan references the processed files.
- **Effort:** ~1 day.

### Gap E — Proxy preview after each stage (Resolve Controller renders 720p H.264)
- **What:** After the timeline, color, and audio stages, the Resolve Controller renders a small 720p H.264 proxy to `08_Proxy_Media/` so the owner can preview in the browser without opening Resolve.
- **Why:** The proposal's section 9.1 says "the Resolve Controller renders a small H.264 proxy (720p) after timeline, color and audio stages, so the owner can review in a browser without opening Resolve."
- **Where:** New controller command `render_proxy` + a dashboard preview endpoint + the Timeline/Approvals pages show a `<video>` player.
- **Effort:** ~1 day.

### Gap F — Test clips with known defects (for QC testing)
- **What:** Add 3 test clips with known defects: (a) inserted black frames, (b) audio at -10 LUFS (too loud), (c) 3-frame audio offset. The post-render QC tests use these to verify each check fires.
- **Why:** The proposal's section 11.1 says "Test clips with known defects (inserted black, -10 LUFS audio, 3-frame offset)". My current tests use a zero-frame clip but not these specific defects.
- **Where:** `app/tests/_fixtures.py` (generate the 3 defect clips with ffmpeg) + `test_phase5.py` (add tests that each QC check fires on the right defect).
- **Effort:** ~0.5 day.

### Gap G — AI-content disclosure flag for platforms
- **What:** When A08 marks any asset as AI-generated, the platform packages (A11) include the platform's AI-content disclosure flag (YouTube asks creators to disclose realistic altered or synthetic content).
- **Why:** The proposal's section 9.5 says "Add the platform's AI-content disclosure flag when A08 marks AI-generated assets in the video."
- **Where:** `app/agents/a08_real.py` (add an `ai_generated: bool` field to the rights report) + `app/agents/a11_real.py` (set the disclosure flag per platform) + the platform metadata.
- **Effort:** ~0.5 day.

### Gap H — Resolve Controller "screenshot of the timeline page" after each command (OPTIONAL)
- **What:** The proposal's section 7.2 step 4 says "after: save the project and report result + screenshot of the timeline page." The controller should capture a screenshot of Resolve's timeline after each command.
- **Why:** This is a nice-to-have for the audit trail; the proposal explicitly mentions it.
- **Where:** `resolve_controller/controller/adapter.py` (add a `screenshot` step — only on macOS/Windows where pyautogui is available).
- **Effort:** ~0.5 day (and it's optional — pyautogui is brittle).

---

## 5. What I've ALREADY built that the proposal asks for (no gap)

| Proposal section | What it asks for | Already built |
|---|---|---|
| 2 (architecture) | Custom Python orchestrator, no n8n | ✅ Phase 2 |
| 3 (tech stack) | Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Redis + Dramatiq, PostgreSQL 16, Next.js + Tailwind, ffmpeg/PySceneDetect/whisper/pHash, DaVinciResolveScript, LLM client, Docker Compose, pytest | ✅ all in Phases 2–6 |
| 4 (orchestrator) | Deterministic state machine, advance(), 13 task states, idempotency, retries, SUPERSEDED cascade, reaper, audit log | ✅ Phase 2 + Phase 7 |
| 5 (database) | 11 tables | ✅ Phase 2 |
| 6 (agent framework) | BaseAgent, Pydantic schemas, tool allow-list, source-of-truth validator, 11 agents, versioned configs | ✅ Phases 2–6 |
| 7 (Resolve Controller) | Polling service, allow-list, no delete, .drp backup, one command at a time, probe script | ✅ Phase 3 |
| 8 (workflow) | Rights at intake + final, final render gate, package gate separate from publish gate, manual delivery | ✅ Phases 2–6 |
| 9 (dashboard) | 8 pages | ✅ Phases 2–6 (9 pages) |
| 9.4 (security) | JWT + RBAC, secrets in env, no delete, read-only originals, nightly backup, HTTPS | ✅ Phase 2 |
| 10 (roadmap) | 7 phases, ~26 weeks, Gate A/B/C | ✅ Phase 1 plan + Phase 7 runbook |
| 11 (testing) | Unit + integration + e2e + failure drills | ✅ 102 tests + 11 drills (Phase 7) |

---

## 6. Open questions the owner must decide (from the proposal's section 11.3)

| # | Question | Affects | My default if no answer |
|---|---|---|---|
| Q1 | Final product name (the proposal flags "Davance Resolve" as too close to "DaVinci Resolve" trademark) | Repo name, all docs, the dashboard title | Keep "Davance Resolve" for now; the owner can rename later |
| Q2 | Single-owner or multi-tenant (several clients with their own channels)? | Database schema (a `tenant_id` column) | Single-owner (no multi-tenant) |
| Q3 | Which LLM + image model, and monthly budget per project? | `agent_configs` (model_id), cost caps | Mock provider for dev; the owner configures a real one for production |
| Q4 | Is there an editor in the loop for audio mix and transitions, or must those be automated? | The capability matrix + A06's plan | Manual-assisted (agent writes markers + checklist; editor finishes) |
| Q5 | Which existing agents/bots should Phase 1 audit? | (Already done — Phase 1 found none) | n/a |
| Q6 | Edit workstation OS (Windows or macOS) + storage (NAS or local SSD)? | Resolve Controller paths + env vars | Both are documented; the owner confirms on-station |
| Q7 | Which platforms at launch: YouTube only, or YouTube + Facebook + Instagram? | PublisherWorker + A11 | All 3 with manual delivery as the fallback |
| Q8 | Which keyword data source for A10? | A10's keyword provenance | "web_lookup" with "Estimated — verify with a real keyword tool" |

---

## 7. Summary

**Already done:** 10 of 12 fixes + the full architecture (Phases 1–7, 102 tests).

**Real gaps (8 items, ~5 days):**
- Gap A: `final_color` + `final_audio` owner gates (~1 day)
- Gap B: Split THUMBNAIL_SEO into separate stages (~0.5 day)
- Gap C: Expand the capability matrix to API / file-based / manual-assisted (~0.5 day)
- Gap D: ffmpeg audio clean-up pipeline (~1 day)
- Gap E: Proxy preview after each stage (~1 day)
- Gap F: Test clips with known defects (~0.5 day)
- Gap G: AI-content disclosure flag (~0.5 day)
- Gap H: Resolve Controller timeline screenshot (~0.5 day, OPTIONAL)

**Open questions for the owner (8 decisions):** Q1–Q8 above.

**Gate C prerequisites (still pending on-station):** the Resolve Controller probe, Gate A, Gate B, Gate C, backup + restore, platform credentials, LLM provider.

**Awaiting owner approval to proceed with Gaps A–G (skip H).**
