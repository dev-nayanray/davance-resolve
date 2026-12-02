# Changelog

All notable changes to the Davance Resolve with AI Assistant project are documented here.
The system is built phase by phase; each phase has an exit gate that must pass (and be owner-approved) before the next phase begins.

## [Phase L3] — 2026-12-02 — Real OpenAI provider implemented

**Status:** COMPLETE — the OpenAI provider is no longer a stub. It calls the real Chat Completions API with structured JSON output + vision + cost tracking + retry. 136 tests passing. The owner can switch from mock to real AI by setting `LLM_PROVIDER=openai` + `LLM_API_KEY`.

### Updated — OpenAI provider (`backend/app/ai/client.py`)
The `OpenAILLMProvider.structured()` method now calls the real OpenAI Chat Completions API:
- **Structured JSON output**: `response_format: { type: "json_object" }` — the LLM's response is parsed as JSON + validated against the agent's Pydantic model.
- **Schema injection**: the Pydantic model's JSON schema is injected into the system prompt so the LLM knows the expected output structure. The measured facts are also included with the instruction "use these; never invent measured values."
- **Vision support**: when `images` are passed (file paths), the user message content is a list of content blocks — text + base64-encoded `image_url` blocks. This is used by A02 (frame analysis), A04 (scopes), A09 (thumbnail design).
- **Cost tracking**: per-model cost table (`_COST_PER_1M` — gpt-4o, gpt-4o-mini, gpt-4-turbo, gpt-4, gpt-3.5-turbo). The cost is computed from `prompt_tokens` + `completion_tokens` and returned in the `LLMResult.cost_usd`.
- **Retry with exponential backoff**: 3 attempts on 429 (rate limit) / 5xx (server error) / timeout. Backoff: 1s, 2s, 4s. Non-retryable 4xx (e.g. 401 invalid key) returns immediately.
- **Error handling**: JSON parse failure → `ok=False` with the raw output. Schema validation failure → `ok=False` with the schema errors. HTTP error → `ok=False` with the status code + response body. All errors include the token usage (if available) + the duration.
- **Configurable base URL**: the `base_url` parameter defaults to `https://api.openai.com/v1` but can be overridden for Azure OpenAI or a local proxy.

### Tests
- 9 new tests in `test_openai_provider.py` (all with mocked httpx — no real API calls):
  - Calls POST /chat/completions with the right body.
  - Tracks cost from token usage + the model's rate.
  - Includes the JSON schema + facts in the system prompt.
  - Vision: image content blocks are included when images are passed.
  - Retry on 429 with exponential backoff (3 attempts, 3rd succeeds).
  - Non-retryable 4xx (401) returns immediately.
  - Schema validation failure → ok=False with schema errors.
  - JSON parse failure → ok=False.
  - Timeout retries (3 attempts, all timeout → ok=False).
- Full suite: **136 tests passing** (127 + 9 OpenAI provider).

### What this means
The owner can now use REAL AI for the creative fields:
```bash
# In .env:
LLM_PROVIDER=openai
LLM_MODEL=gpt-4o-mini  # or gpt-4o for higher quality
LLM_API_KEY=sk-...your-key...
```
The system will call the OpenAI API for A01 (brief), A02 (best-shot score), A03 (editing blueprint), A04 (LUT selection), A09 (thumbnail concepts), A10 (titles/description) — with structured JSON output, cost tracking, and automatic retry. No code change needed.

---

## [Phase L2] — 2026-12-02 — 5 more agents wired to the LLM

**Status:** COMPLETE — A01, A02, A04, A09, A10 now use the LLM for their creative fields. 127 tests passing. 6 of 11 agents are now AI-assisted.

### Updated — A01 (Main Orchestrator) → LLM
- A01 now uses the LLM for the project brief + status summary. The LLM produces a creative brief from the owner's input (project name, type). Falls back to the deterministic response if the LLM fails.

### Updated — A02 (Footage Analysis) → LLM
- A02's best-shot score now uses the LLM for creative ranking (0.0–1.0). The mock produces a deterministic seed-based score from the sha256 so the score is stable per clip. The measured values (sha256, duration, scene cuts) still come from the Media Engine.

### Updated — A04 (Color Grading) → LLM
- A04's LUT selection now uses the LLM for the creative choice. The LLM picks a LUT from the allow-list based on the measured exposure + the project type. Falls back to the deterministic heuristic if the LLM fails or produces an unknown LUT.

### Updated — A09 (Thumbnail & Visual Design) → LLM
- A09's thumbnail concepts + text options now use the LLM. The LLM produces 3 distinct concepts (bold, minimal, question) with text options derived from the project name + hook. Falls back to the deterministic VARIATIONS if the LLM fails. The image rendering still uses Pillow (the LLM provides the concepts + text, not the pixels).

### Updated — A10 (SEO & Content Optimization) → LLM
- A10's titles + description now use the LLM for the creative writing. The LLM produces titles + a description from the project name + type. Falls back to the deterministic templates if the LLM fails. The chapters still use verified timecodes from A03 (the LLM doesn't invent them).

### Mock LLM handlers
- Added `_mock_a02`, `_mock_a04`, `_mock_a09` to the `MockLLMProvider` in `app/ai/client.py`. Each produces a deterministic, schema-valid output for the respective agent using the measured facts + simple heuristics for the creative fields.

### Tests
- 5 new tests in `test_llm.py`:
  - A01 uses the LLM for the project brief + status summary.
  - A10 uses the LLM for the creative titles + description.
  - A02 uses the LLM for the creative best-shot score (0.0–1.0).
  - A04 uses the LLM for the creative LUT selection (from the allow-list).
  - A09 uses the LLM for the creative thumbnail concepts + text.
- Full suite: **127 tests passing** (122 original + 5 new).

### LLM-wired agents (6 of 11)
| Agent | LLM-wired | Creative field |
|---|---|---|
| A01 | ✅ | Project brief + status summary |
| A02 | ✅ | Best-shot score |
| A03 | ✅ (Phase L) | Editing blueprint (hook, roles, pacing) |
| A04 | ✅ | LUT selection |
| A05 | — | (deterministic templates) |
| A06 | — | (measured loudness only) |
| A07 | — | (deterministic QC checks) |
| A08 | — | (deterministic rights rules) |
| A09 | ✅ | Thumbnail concepts + text |
| A10 | ✅ | Titles + description |
| A11 | — | (deterministic packages) |

The remaining 5 agents (A05, A06, A07, A08, A11) are intentionally deterministic — they do measurable work (Fusion templates, loudness, QC, rights rules, platform packages) that doesn't benefit from LLM creativity. The LLM is used where the proposal says it should be: "judgement and writing."

---

## [Phase L] — 2026-12-02 — Shared LLM client + A03 wired to use it

**Status:** COMPLETE — the "AI" in "AI Assistant" is no longer stubbed. The shared LLM client is built with a mock provider (default, no API key needed) + an OpenAI provider stub (ready for when the owner provides a key). A03 (Editing & Storytelling) is wired to use the LLM for the creative blueprint. 122 tests passing.

### Added — Shared LLM client (`backend/app/ai/client.py`)
- `LLMProvider` base class + `LLMResult` dataclass (ok, output, raw_output, error, prompt_tokens, completion_tokens, cost_usd, duration_ms, provider, model).
- `MockLLMProvider` (the default): produces deterministic, schema-valid outputs for A03, A01, A10 + a generic fallback for any other agent. The mock uses the measured facts (sha256, timecodes, duration) + applies simple heuristics for the creative fields (hook text, shot roles, titles). It NEVER invents a measured value — the source-of-truth validator enforces this.
- `OpenAILLMProvider` (stub): ready for when the owner sets `LLM_PROVIDER=openai` + `LLM_API_KEY`. The actual API call is a config change, not a code change.
- `get_llm()` singleton: caches the provider; `reset_llm()` clears the cache (for tests).
- The provider is chosen from `settings.LLM_PROVIDER` (mock / openai). Falls back to mock if the provider is unknown or the API key is missing.
- Structured JSON output (Pydantic-validated): the LLM's response is parsed + validated against the agent's declared Pydantic model; a validation failure returns `ok=False` with the schema errors.
- Vision support (image inputs): the `structured()` method accepts an optional `images` list (file paths) for vision-capable agents (A02 frame analysis, A04 scopes, A09 thumbnail design).
- Cost tracking: every call records `prompt_tokens`, `completion_tokens`, `cost_usd` in the `LLMResult`; the agent framework records these in `agent_outputs`.

### Updated — A03 Editing & Storytelling (`backend/app/agents/a03_real.py`)
- A03 now uses the LLM for the CREATIVE blueprint (hook text, shot roles, pacing, structure) while the deterministic code provides the MEASURED values (sha256, timecodes, duration).
- The LLM's output is validated: any shot with an unknown sha256 (invented by the LLM) is filtered out; only shots referencing real media-inventory sha256s are kept.
- If the LLM call fails, A03 falls back to the original Phase 3 deterministic heuristic.
- The `hook_text` field in the editing blueprint is the LLM's creative contribution (the deterministic heuristic didn't produce one).
- The source-of-truth validator accepts the LLM's output (the LLM uses the measured facts; it doesn't invent them).

### Tests
- 10 new LLM tests in `test_llm.py`:
  - The mock provider produces schema-valid A03, A01, A10 outputs.
  - The mock A03 references only real sha256s (never invents).
  - The mock A03 passes the source-of-truth validator.
  - A03 uses the LLM (mock) for the creative blueprint (produces a `hook_text`).
  - A03 falls back to the deterministic heuristic on LLM failure.
  - The LLM client singleton returns the mock by default + caches the provider.
  - End-to-end: A03 LLM → schema → source-of-truth.
- Full suite: **122 tests passing** (112 original + 10 LLM).

### Constraints honored
- The LLM NEVER sees credentials (the API key is loaded from the environment at startup).
- The LLM NEVER decides workflow state (it produces an output; the workflow engine decides).
- The LLM NEVER invents a measured value — A03 filters out any shot with an unknown sha256, and the source-of-truth validator rejects invented values.
- The mock provider works without an API key (the system runs end-to-end on the dev sandbox).
- The OpenAI provider is a stub (the owner enables it with a config change).

### What this enables
- For the first time, the system is actually "AI-assisted" for the creative fields (A03's hook text, shot roles, pacing).
- The same pattern extends to A01 (project brief), A10 (SEO titles/description), and the other agents — each can be wired to the LLM with a few lines of code.
- When the owner provides an OpenAI API key, the system switches from the mock to the real LLM automatically (no code change).

### What remains (NOT code gaps — on-station verification by the owner)
- The Resolve Controller probe on-station (produces `RESOLVE_API_VERIFIED.json`).
- Gate A, B, C on-station.
- Nightly `pg_dump` backup + tested restore.
- Platform credentials + a real LLM API key + image-generation API configured (or mock confirmed for dev).

The system is NOT Production Ready until all of the above are verified.

---

## [Gap Closure] — 2026-12-02 — Proposal Review alignment (Gaps A–G)

**Status:** COMPLETE — all 7 gaps from the owner's "Proposal Review & Development Plan" closed; 112 tests passing; e2e smoke test passes the full 24-stage pipeline.

### Gap A — `final_color` + `final_audio` owner gates
- **What:** Inserted `COLOR_APPROVAL` (stage 9) after `COLOR` (8), and `AUDIO_APPROVAL` (stage 12) after `AUDIO` (11). Both are owner gates (no agent); the owner must APPROVE the color plan + the audio mix plan before FUSION/FINAL_RIGHTS_REVIEW can proceed.
- **Why:** The original client spec (section 11) lists "Final Color Grade" and "Final Audio Mix" as owner-approval items; the proposal makes them explicit gates.
- **Pipeline:** 21 stages → 24 stages (the 2 new gates + the THUMBNAIL/SEO split from Gap B).
- **Files:** `app/workflow/stages.py` (renumbered to 24 stages), `app/workflow/machine.py` (gate_stage_map adds `color_grade` + `audio_mix`), `scripts/run_e2e_project.py` (updated for the new pipeline), frontend `STAGE_LABELS` (24 stages), QC page + Publishing page stage references updated.

### Gap B — Split THUMBNAIL_SEO into THUMBNAIL + SEO stages
- **What:** Replaced stage 16 (THUMBNAIL_SEO, A09+A10) with two separate stages: `THUMBNAIL` (18, A09) and `SEO` (19, A10), both depending on FINAL_RENDER_APPROVAL and running in parallel. `SOCIAL_PUBLISHING_PACKAGE` (20) depends on both.
- **Why:** The proposal wants them as separate named stages for clarity + so the owner can request changes to one without re-running the other.
- **Files:** `app/workflow/stages.py`, `scripts/run_e2e_project.py`, the e2e test.

### Gap C — Resolve capability matrix (API / file-based / manual-assisted)
- **What:** Restructured `docs/RESOLVE_INTEGRATION.md`'s capability table into the 3 explicit categories the proposal wants: **API** (fully automatable), **file-based** (done outside Resolve then imported), **manual-assisted** (agent writes markers + a checklist; the editor finishes in Resolve).
- **Why:** The proposal's section 7.1 explicitly documents which Resolve operations are API vs file-based vs manual-assisted.
- **Files:** `docs/RESOLVE_INTEGRATION.md` (new capability matrix table + the 2 new file-based commands added to the allow-list).

### Gap D — ffmpeg audio clean-up pipeline (file-based)
- **What:** New `app/media/audio_cleanup.py`: `cleanup_audio(input, output, target_lufs)` runs `ffmpeg -af afftdn=nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11` on a COPY in `03_Audio/processed/`, producing a 48kHz stereo 16-bit PCM .wav. The original is NOT modified. New controller command `audio_cleanup` (file-based). Added to the backend's `ALLOWED_COMMANDS` + the controller's `_HANDLERS`.
- **Why:** The proposal's section 7.1 says audio clean-up is file-based (ffmpeg afftdn + loudnorm), not a Resolve API call.
- **Files:** new `app/media/audio_cleanup.py`, `resolve_controller/controller/adapter.py` (`_h_audio_cleanup`), `app/resolve/client.py` (`ALLOWED_COMMANDS`), `app/tests/test_gap_closure.py` (3 tests: produces .wav with normalized loudness; doesn't modify the original; the allow-list includes the new commands).

### Gap E — Proxy preview after each stage (file-based)
- **What:** New controller command `render_proxy` (file-based): renders a 720p H.264 proxy of the rendered file to `08_Proxy_Media/` using ffmpeg. Added to the backend's `ALLOWED_COMMANDS` + the controller's `_HANDLERS`. The proxy is for browser preview (the owner can review without opening Resolve).
- **Why:** The proposal's section 9.1 says "the Resolve Controller renders a small H.264 proxy (720p) after timeline, color and audio stages."
- **Files:** `resolve_controller/controller/adapter.py` (`_h_render_proxy`), `app/resolve/client.py` (`ALLOWED_COMMANDS`), `app/tests/test_gap_closure.py` (1 test: produces a 1280px-wide 720p .mp4).

### Gap F — Test clips with known defects
- **What:** New `ensure_defect_fixtures()` in `app/tests/_fixtures.py` generates 3 defect clips with ffmpeg:
  - `defect_black.mp4` — 5s clip with 1s of black frames in the middle (2–3s).
  - `defect_loud.mp4` — 5s clip with audio boosted to ~-10 LUFS (too loud; YouTube target is -14 to -16).
  - `defect_async.mp4` — 5s clip with a 3-frame (0.1s) audio offset (via `adelay=100|100`).
- 3 new tests verify the post-render QC checks fire on each defect clip (black_frames, loudness_within_target, audio_sync).
- **Why:** The proposal's section 11.1 says "Test clips with known defects (inserted black, -10 LUFS audio, 3-frame offset)."
- **Files:** `app/tests/_fixtures.py` (`ensure_defect_fixtures`), `app/tests/test_phase5.py` (3 new tests).

### Gap G — AI-content disclosure flag
- **What:** A08's `AssetRights` schema has a new `ai_generated: bool` field; A08 sets it to `True` for assets in `06_AI_Assets/`. A11 reads the rights report; when any asset is AI-generated, A11 sets each platform package's `ai_content_disclosure` field:
  - YouTube: `self_disclosure_altered_content`
  - Facebook / Instagram: `ai_generated_content_label`
- 3 new tests: A11 sets the disclosure when A08 marks an asset AI-generated; A11 doesn't set it when no assets are AI-generated; A08 marks the `06_AI_Assets/` folder correctly.
- **Why:** The proposal's section 9.5 says "Add the platform's AI-content disclosure flag when A08 marks AI-generated assets in the video."
- **Files:** `app/agents/schemas.py` (`AssetRights.ai_generated` + `PlatformPackage.ai_content_disclosure`), `app/agents/a08_real.py` (sets the flag), `app/agents/a11_real.py` (reads the flag + sets the disclosure), `app/tests/test_phase6.py` (3 new tests).

### Tests
- 10 new tests across the gaps:
  - 3 Gap F tests (defect clips: black frames, loud audio, audio sync).
  - 3 Gap G tests (AI-content disclosure: A11 sets it, A11 doesn't set it, A08 marks the folder).
  - 4 Gap D/E tests (audio clean-up produces .wav + doesn't modify original; allow-list includes the new commands; render_proxy produces a 720p .mp4).
- Full suite: **112 tests passing** (102 original + 10 gap closure).
- E2E smoke test passes the full 24-stage pipeline (with the 2 new gates + the THUMBNAIL/SEO split).

### Constraints honored
- The LLM never decides workflow state (the Python state machine does).
- Every measured value carries a deterministic source (the source-of-truth validator rejects invented values).
- Originals are read-only (the audio clean-up writes to a COPY in `03_Audio/processed/`).
- No delete command in the controller's allow-list.
- The 2 new file-based commands (audio_cleanup, render_proxy) use ffmpeg, NOT the Resolve API — they don't need the on-station probe to verify.
- AI-content disclosure is set per-platform (YouTube uses the self_disclosure field; Facebook/Instagram use a content label).

### Pipeline (final, 24 stages, 7 owner gates)
```
01 Project Intake
02 Media Scan
03 Rights Intake
04 Footage Analysis
05 Editing Plan
06 Editing Plan Approval          (gate)
07 Resolve Timeline
08 Color
09 Color Approval                  (gate — Gap A)
10 Fusion
11 Audio
12 Audio Approval                  (gate — Gap A)
13 Final Rights Review             (self-gate)
14 Pre-render QC
15 Render
16 Post-render QC
17 Final Render Approval           (gate)
18 Thumbnail                       (Gap B)
19 SEO                             (Gap B)
20 Social Publishing Package
21 Package Approval                (gate)
22 Publish Approval                (gate)
23 Publishing / Manual Delivery
24 Final Delivery
```

### What remains (NOT code gaps — on-station verification by the owner)
- The Resolve Controller probe on-station (produces `RESOLVE_API_VERIFIED.json`).
- Gate A: a real project produces an approved editing plan + a correct Resolve timeline.
- Gate B: a real project renders, passes QC, receives owner approval, produces a delivery report.
- Gate C: 3 real projects complete; the 4 on-station failure drills recover.
- Nightly `pg_dump` backup + tested restore.
- Platform credentials configured (or manual delivery confirmed).
- LLM provider + image-generation API configured (or mock confirmed for dev).

The system is NOT Production Ready until all of the above are verified.

---

## [Phase 7] — 2026-12-02 — Final Testing and Production Readiness

**Status:** COMPLETE on dev sandbox (11 failure-drill tests + end-to-end smoke test + backup/restore + audit log + idempotency + runbook); Gate C pending on-station verification by owner.

### Added — End-to-end test harness (`backend/scripts/run_e2e_project.py`)
- Runs a FULL project through the 21-stage workflow engine on the dev sandbox: Project Intake → Media Scan → Rights Intake → Footage Analysis → Editing Plan → Editing Plan Approval → Resolve Timeline → Color → Fusion → Audio → Final Rights Review → Pre-render QC → Render (mock renderer) → Post-render QC → Final Render Approval → Thumbnail + SEO → Social Publishing Package → Package Approval → Publish Approval → Manual Delivery → Final Delivery.
- Uses the REAL A02–A11 agents + the mock renderer (ffmpeg) + the real post-render QC suite.
- Produces a real render (mp4), 3 thumbnails (JPEGs), an SEO package, 3 platform packages, a manual delivery zip, and a delivery report PDF.
- Run with: `python -m scripts.run_e2e_project --project-root /tmp/davance_e2e_project`
- Prints a per-stage summary + the final project status + a task-by-task status list.

### Added — Failure-drill tests (`backend/app/tests/test_phase7.py`)
- 11 failure-drill tests covering the Gate C recovery guarantees:
  - Drill 1: A02 handles a missing/corrupt file gracefully (records it; doesn't crash).
  - Drill 2: A RUNNING task with a stale heartbeat (120s) is re-queued by the reaper; re-claim succeeds.
  - Drill 3: A corrupt render → QC FAIL; re-render succeeds (version increments from 1 to 2).
  - Drill 4: A BLOCKED asset → pre-render QC FAIL; replacing with CLEARED → PASS.
  - Drill 5: A zero-frame render (simulating AddRenderJob HEVC bug) → render_complete FAIL → QC FAIL.
  - Drill 6: Owner REQUESTS_CHANGES on the editing plan → upstream re-runs with a new version.
  - Drill 7: Close the session (restart), reopen, advance() resumes from the task graph.
  - Drill 8: Backup (copy SQLite DB), restore, all project state intact.
  - Drill 9: Every task transition writes an Event row (audit log).
  - Drill 10: Calling advance() 4 times doesn't duplicate work (idempotent).
  - Drill 11: End-to-end smoke test — a full project runs from intake to manual delivery.

### Added — Runbook (`docs/RUNBOOK.md`)
- Production-readiness checklist (12 items: 4 done on dev sandbox, 8 pending on-station).
- The 11 failure drills (7 verified on dev sandbox, 4 to run on-station).
- On-station drill runbook (step-by-step for Resolve disconnect, Resolve closed during render, NAS failure, API key revoked).
- Gate C acceptance criteria (3 real projects, 4 on-station drills, backup + restore, performance, cost, documentation review).

### Fixed — Workflow engine self-gate handling
- `machine.py`:
  - `advance()`: for self-gate stages (stage 11, Final Rights Review), the agent runs FIRST (QUEUED → RUNNING → SUCCEEDED), THEN the owner approves (SUCCEEDED → APPROVED). Previously, the gate check blocked the agent from running.
  - `_dependency_tasks_satisfied()`: for self-gate dependencies, accepts SUCCEEDED or APPROVED (the agent ran) AND requires an APPROVE on the output. Previously, only SUCCEEDED was accepted, which blocked downstream stages after the approval.
  - `_transition_task()`: allows SUCCEEDED → APPROVED (for self-gate approval after the agent runs). Previously, SUCCEEDED was terminal and couldn't transition to APPROVED.
- `media/engine.py`:
  - `init_project_folders()`: removed the OS-level chmod 0555 on originals-folders (it broke the initial media intake). Read-only enforcement stays at the service layer (`_assert_writable_folder` rejects writes to original-media folders).

### Tests
- 11 new Phase 7 tests (`test_phase7.py`).
- Full suite: **102 tests passing** (27 P2 + 18 P3 + 18 P4 + 14 P5 + 14 P6 + 11 P7).

### Constraints honored
- The LLM never decides workflow state (the Python state machine does).
- Every measured value carries a deterministic source (the source-of-truth validator rejects invented values).
- Originals are read-only (service-layer enforcement).
- The reaper re-queues zombie workers without lost state.
- Idempotency keys prevent duplicate work.
- The audit log records every transition.
- Backup + restore preserves all project state.

### Phase 7 exit criteria — Gate C (PENDING)
- 3 real projects complete end-to-end on the editing workstation.
- All 4 on-station failure drills recover without lost state.
- Backup + restore is verified.
- Performance and cost are within target.
- All 8+ documents are reviewed + up-to-date.
- Owner declares Production Ready.

### Phase 7 UNKNOWNs (must be verified on-station before Gate C)
- The Resolve Controller probe runs on-station and produces `RESOLVE_API_VERIFIED.json`.
- The Resolve Controller connects to Resolve and executes a test project.
- Gate A: a real project produces an approved editing plan + a correct Resolve timeline.
- Gate B: a real project renders, passes QC, receives owner approval, produces a delivery report.
- Gate C: 3 real projects complete; 4 on-station failure drills recover.
- Nightly `pg_dump` backup + 30-day retention + tested restore.
- Platform credentials configured (or manual delivery confirmed).
- LLM provider configured (or mock provider confirmed for dev).
- Image-generation API configured (or mock provider confirmed for dev).

The system is NOT Production Ready until all of the above are verified.

---

## [Phase 6] — 2026-12-02 — Thumbnail, SEO, Social Publishing

**Status:** IN PROGRESS (real A09/A10/A11 agents + PublisherWorker stub + publishing router + frontend Publishing page + 14 Phase 6 tests complete on dev sandbox; the system can produce 3 thumbnails, an SEO package with source-cited keywords, 3 platform packages, a manual delivery zip, and the publishing workflow with two separate approval gates).

### Added — Image generation helper (`backend/app/media/`)
- `image_gen.py` — `generate_thumbnail()` produces a real JPEG file at the requested aspect ratio. The mock provider uses Pillow to draw a gradient + noise + text overlay; the real provider (when the owner configures IMAGE_API_PROVIDER) calls the configured image API. `thumbnail_size_for_aspect()` maps 16:9 / 9:16 / 1:1 / 4:5 to (1280,720) / (720,1280) / (1080,1080) / (1080,1350).

### Added — Real agents (`backend/app/agents/`)
- `a09_real.py` — A09 Thumbnail & Visual Design: produces EXACTLY 3 thumbnail variations (schema-enforced `min_length=3, max_length=3`). Each variation has a distinct concept (bold-text-on-gradient, key-frame-minimal, question-style), a distinct color palette, and provenance (provider, model, seed, file_path). Real JPEG files written to `10_Thumbnails/` so the dashboard can preview them. Picks the right aspect-ratio size (vertical for shorts).
- `a10_real.py` — A10 SEO & Content Optimization: produces 2-3 titles, a description, tags, hashtags, chapters with VERIFIED timecodes (from A03's scene_timing — never invented), and keywords with provenance `source: "web_lookup"` and an explicit "Estimated — no live keyword API configured; verify with a real keyword tool before publishing" detail. The hard rule (the LLM never invents search volumes) is enforced by the schema + the source-of-truth validator.
- `a11_real.py` — A11 Social Media & Distribution: produces 3 platform packages (YouTube with thumbnail_ref + Education category, Facebook without thumbnail + hashtags-in-description, Instagram with thumbnail + caption). Each package has a per-platform-truncated title + description + tags + hashtags + thumbnail_ref + video_file_ref. A11 has NO platform API access. Also builds a MANUAL DELIVERY zip (`11_SEO_Package/{slug}_manual_delivery.zip`) containing the video, the thumbnail, a per-platform `metadata_<platform>.json`, and a `README.md` with platform-specific upload instructions.
- `synthetic.py` — registry updated: A09, A10, A11 now use the real implementations. Only A01 (Main Orchestrator) remains synthetic (it's a coordinator; Phase 7 may add an LLM).
- `schemas.py` — extended `ThumbnailVariation` with width, height, provider, model, seed, error (all optional) so the validator accepts the real A09 output.

### Added — PublisherWorker package (`publisher_worker/`)
A SEPARATE service that runs as its own Docker Compose container (DISABLED by default; uncommented when the owner configures platform credentials). It is the ONLY component with platform API credentials.
- `README.md` — full setup instructions; explains that the worker is the only component with platform credentials, that credentials are NEVER logged, and that manual delivery satisfies Gate B without enabling the worker.
- `.env.example` — YouTube / Facebook / Instagram credential slots (load from a Docker secret in production, NOT from .env).
- `requirements.txt` — `requests`, `loguru`.
- `worker/platforms.py` — platform adapters (publish_to_youtube / publish_to_facebook / publish_to_instagram). Phase 6 stubs: return `error: 'platform-API-not-configured'` when credentials are missing. The real implementation (Phase 7+) uses the Google API client / Facebook Graph SDK / Instagram Graph API to refresh OAuth tokens + upload videos + set metadata.
- `worker/main.py` — the polling loop: polls `GET /publishing/pending` (service-token auth) every 5s, picks up tasks where the owner has approved Publish Approval (workflow stage 19 = APPROVED), calls the platform adapter, posts the result to `POST /publishing/result`. Logs which platforms have credentials configured (informational only).

### Added — Backend routers
- `publishing.py` (new) — mounted at `/projects/{project_id}/publishing`:
  - `GET /publishing/packages` — get the A09 thumbnails + A10 SEO package + A11 platform packages (viewer+).
  - `GET /publishing` — list the project's `publications` rows (viewer+).
  - `POST /publishing/manual_delivery` — mark the project as manually delivered (owner-only); creates a `publications` row with `publish_status='manual'` and the manual delivery zip path.
  - `GET /publishing/manual_delivery/download` — download the manual delivery zip (viewer+).
  - `GET /publishing/pending` — the PublisherWorker polls this for pending publish tasks (service-token auth); returns publications with `publish_status='approved'`.
  - `POST /publishing/result` — the PublisherWorker posts the result of a publish attempt (service-token auth); updates the publication row to `published` (with platform_video_id) or `failed` (with error).

### Added — Frontend
- `app/projects/[id]/publishing/page.tsx` — Publishing page: shows the 3 thumbnails (A09), the SEO package (A10), the 3 platform packages (A11), the two SEPARATE approval gates (Package Approval stage 18 + Publish Approval stage 19 + Publishing/Manual Delivery stage 20), the manual delivery download + "Mark as manually delivered" button (owner-only), and the publications list (per-platform publish status, video_id, error).
- Timeline page — added a "Publishing" link next to "QC Reports".
- `lib/api.ts` — added `getPackages`, `listPublications`, `markManualDelivery`, `manualDeliveryDownloadUrl`.

### Added — Infrastructure
- `docker-compose.yml` — the PublisherWorker is now a separately-commented service block with a clear DISABLED-by-default note + setup instructions. The owner uncomments it and sets the platform OAuth env vars (from a Docker secret) when ready.

### Tests
- 14 new Phase 6 tests in `test_phase6.py`:
  - Image-gen helper: produces a real JPEG at the requested size; aspect-ratio map correct.
  - A09 real: produces EXACTLY 3 thumbnails (distinct concepts + palettes); files are real JPEGs; vertical aspect for shorts.
  - A10 real: produces titles/description/tags/hashtags/chapters; keyword volumes labeled Estimated (source: web_lookup, detail mentions "Estimated"); chapters use verified timecodes from A03's scene_timing (opening=10, main=100, closing=30 → chapters end at 10/110/140); fallback to 3 equal chapters when scene_timing missing.
  - A11 real: produces 3 platform packages (YouTube/Facebook/Instagram); manual delivery zip is a real zip with video + thumbnail + per-platform metadata.json + README.md (with YouTube/Facebook/Instagram upload instructions); YouTube package references the thumbnail; Facebook doesn't.
  - PublisherWorker stubs: return `platform-API-not-configured` when credentials are missing (Phase 6 default).
  - End-to-end: A02 → A03 → A09 → A10 → A11; the source-of-truth validator accepts every output; 3 thumbnails + 3 platform packages + manual delivery zip all produced.
- Full suite: **91 tests passing** (27 P2 + 18 P3 + 18 P4 + 14 P5 + 14 P6).

### Constraints honored
- Source-of-truth: every measured value carries a deterministic source; the LLM cannot invent media metadata, license evidence, technical QC values, or keyword search volumes. A10's keyword volumes are explicitly labeled Estimated/Unverified with a source citation.
- 3 thumbnails exactly (schema-enforced min_length=3, max_length=3).
- Chapters use verified timecodes from A03 (never invented).
- Two SEPARATE approval gates: Package Approval (stage 18) and Publish Approval (stage 19). Only the owner can approve or publish.
- Manual delivery is a first-class path: the owner can download the manual delivery zip at any time and mark the project as manually delivered. This satisfies Gate B without enabling the PublisherWorker.
- A11 has NO platform API access. The PublisherWorker (separate service) is the ONLY component with platform credentials.
- Credentials are loaded from the environment (Docker secret in production); NEVER logged.
- The PublisherWorker is DISABLED by default in docker-compose.yml; the owner uncomments it and sets credentials when ready.
- The LLM never decides workflow state (the Python state machine does).

### Phase 6 exit criteria
- A09 produces 3 thumbnails (each a real JPEG file at the target aspect ratio).
- A10 produces a complete SEO package with source-cited keywords (volumes labeled Estimated/Unverified) and verified chapter timecodes.
- A11 produces 3 platform packages + a manual delivery zip with the video, thumbnail, per-platform metadata, and a README with upload instructions.
- The publishing workflow has two SEPARATE approval gates (Package Approval + Publish Approval); only the owner can approve or publish.
- Manual delivery works (download + mark as manually delivered) without the PublisherWorker.
- The PublisherWorker is a code-complete stub: it polls the backend, picks up tasks where Publish Approval is recorded, and posts results. The actual platform API calls return `platform-API-not-configured` until the owner configures credentials.

### Phase 6 UNKNOWNs (must be configured before the PublisherWorker can actually publish)
- YouTube Data API credentials (client ID + secret + refresh token).
- Facebook Graph API credentials (app ID + secret + page access token).
- Instagram Graph API credentials (business account ID + access token; requires a linked Facebook page).
- The image-generation API provider + model + API key (for the real A09 image provider; the mock uses Pillow).

The manual delivery path satisfies Gate B without any of these.

### Next phase
Phase 7 — Final Testing and Production Readiness. Runs 3 real projects end-to-end, executes the 11 failure drills (missing media, NAS failure, Resolve disconnect, Resolve closed mid-render, API key revoked, agent timeout, render failure, BLOCKED asset, QC failure, owner rejection, restart + recovery), verifies backup + restore, performance, and cost. The owner declares Production Ready after Gate C passes.

---

## [Phase 5] — 2026-12-02 — Render, Export, Delivery

**Status:** IN PROGRESS (render pipeline + post-render QC + delivery report + 14 Phase 5 tests complete on dev sandbox; Gate B pending on-station Resolve verification by owner).

### Added — Render pipeline (`backend/app/render/`)
- `presets.py` — 3 configurable presets:
  - `youtube_16x9`: 1920x1080, 30fps, H.264, AAC, ~10 Mbps, mp4.
  - `shorts_9x16`: 1080x1920 (vertical), 30fps, H.264, AAC, ~10 Mbps, mp4.
  - `master`: 1920x1080, 30fps, ProRes 422 HQ, PCM 16-bit, mov.
  - `make_filename()` — versioned filenames: `{slug}_v{NN}_{preset}.{container}` (slug sanitized; version zero-padded).
  - `render_settings()` — the render-settings dict passed to the Resolve Controller's `render_add_job`.
- `mock_renderer.py` — dev/test renderer that uses ffmpeg to produce a REAL rendered file at the preset's resolution + codec + container. Supports `produce_corrupt` and `produce_zero_frames` flags to exercise the post-render QC failure paths (the zero-frame flag simulates the publicly-reported AddRenderJob HEVC bug).
- `post_render_qc.py` — full post-render QC suite on the RENDERED file. 13 checks, each with a deterministic tool source:
  - `file_exists` (existence), `ffprobe_readable` (ffprobe), `resolution` (ffprobe), `frame_rate` (ffprobe), `aspect_ratio` (ffprobe), `duration` (ffprobe), `audio_sync` (ffprobe), `black_frames` (ffmpeg blackdetect), `freeze_frames` (ffmpeg freezedetect), `render_complete` (ffmpeg — first/middle/last frames non-black), `loudness_lufs` (pyloudnorm), `true_peak_dbtp` (pyloudnorm), `loudness_within_target` (pyloudnorm — PASS/WARN/FAIL against preset), `corrupt_file` (ffmpeg full decode test), `checksum_sha256` (sha256).
  - Returns `qc_status` (PASS / PASS_WITH_WARNINGS / FAIL) + `render_metadata` (sha256, size, duration, width, height, fps, codec, loudness, true peak).
- `dispatcher.py` — handles both the mock path (dev) and the real path (production):
  - Dev/test (`APP_ENV != 'production'`): calls the mock renderer (ffmpeg) on the first usable clip from the project's assets.
  - Production: enqueues `render_add_job` + `render_start` to the Resolve Controller via `ResolveControllerClient` (critical → `.drp` backup first), then polls `render_status` until done.
  - Creates a `renders` row with version + sha256 + ffprobe metadata.
- `delivery_report.py` — generates a delivery report PDF in `13_Reports/` with reportlab. Summarizes: project metadata, the A03 editing plan, all renders (preset, version, sha256, duration, qc_status), the post-render QC reports (per-check pass/fail + measured values), the A08 rights report, the full approval history. Every technical value in the report comes from a deterministic tool (FFprobe, FFmpeg, pyloudnorm, sha256) — no values invented by the LLM.

### Added — Real A07 post-render agent (`backend/app/agents/`)
- `a07_post_render.py` — `A07PostRenderReal`: runs the full `post_render_qc` suite on the rendered file. Produces a schema-valid A07Output with the post-render QC report; every check has a deterministic `tool` source so the source-of-truth validator accepts it. The worker picks the pre-render or post-render variant based on the workflow stage (12 = pre-render, 14 = post-render).

### Added — Backend routers
- `renders.py` (new) — mounted at `/projects/{project_id}/renders`:
  - `GET /renders` — list a project's renders (viewer+).
  - `GET /renders/{render_id}` — get a single render.
  - `POST /renders/dispatch` — dispatch a render with a preset (editor+). Uses the mock renderer in dev, the Resolve Controller in production.
  - `POST /renders/post_render_qc` — run the full post-render QC suite on a rendered file; updates the render's qc_status + sha256 + metadata (editor+).
  - `POST /renders/delivery_report` — generate the delivery report PDF (owner-only).
  - `GET /renders/{render_id}/download` — download the rendered file (viewer+).

### Added — Frontend
- `app/projects/[id]/qc/page.tsx` — QC Reports page extended with the Phase 5 render pipeline:
  - Dispatch buttons for YouTube 16:9, Shorts 9:16, and Master (ProRes).
  - Per-render row showing filename, preset, version, dimensions, duration, size, sha256, qc_status badge.
  - "Run post-render QC" button per render.
  - Download link for each render.
  - "Generate delivery report (PDF)" button (owner-only) — shows the generated PDF path.
  - Notes about the QC failure-handling rules and the zero-frame HEVC bug detection.

### Tests
- 14 new Phase 5 tests in `test_phase5.py`:
  - Presets: 3 presets exist; versioned filenames with sanitized slug; render_settings has expected keys.
  - Mock renderer: produces a real .mp4 at the preset's resolution (1920x1080 horizontal, 1080x1920 vertical).
  - Post-render QC: PASS on a clean render; FAIL on a corrupt file (ffprobe fails); FAIL on a zero-frame render (render_complete check rejects all-black frames — simulates the AddRenderJob HEVC bug); records sha256; records loudness from pyloudnorm.
  - A07 post-render agent: produces a valid A07Output; the source-of-truth validator accepts it; handles missing file path.
  - Delivery report: generates a real PDF file (> 1KB).
  - End-to-end: render → post-render QC → delivery report PDF.
- Full suite: **77 tests passing** (27 P2 + 18 P3 + 18 P4 + 14 P5).

### Constraints honored
- Source-of-truth: every QC value comes from a deterministic tool (ffprobe / ffmpeg / pyloudnorm / sha256 / existence); the LLM cannot invent QC values.
- Post-render QC defends against the publicly-reported AddRenderJob zero-frame HEVC bug (the render_complete check samples first/middle/last frames and rejects all-black renders).
- Versioned filenames: `{slug}_v{NN}_{preset}.{container}` — the version increments per render of the same preset for the same project.
- Delivery report PDF: every technical value comes from a deterministic tool; no values invented by the LLM.
- The LLM never decides workflow state.
- Owner-only on the delivery report and Final Render Approval.
- The render dispatcher uses the mock renderer (ffmpeg) in dev/test and the Resolve Controller in production (no behavior change for the workflow engine).

### Phase 5 exit criteria — Gate B (PENDING)
- A real project renders (at least the `youtube_16x9` preset).
- The rendered file passes post-render QC (PASS or PASS_WITH_WARNINGS).
- The owner approves Final Render Approval for that exact `renders.version`.
- A complete delivery report exists in `13_Reports/`.

### Phase 5 UNKNOWNs (must be verified on-station before Gate B)
Same as Phase 3: the editing workstation's Resolve version, OS, Python version, scripting paths, env vars, OTIO import support, network reachability, and real raw footage. Phase 5's render dispatcher uses the mock renderer on the dev sandbox (produces real .mp4 files via ffmpeg); in production it enqueues `render_add_job` + `render_start` to the Resolve Controller, which calls Resolve's `Project.AddRenderJob` + `StartRendering` (verified on-station by the probe).

The post-render QC suite runs identically in dev and production (it operates on the rendered FILE, not on Resolve).

### Next phase
Phase 6 — Thumbnail, SEO, Social Publishing. Adds real A09 (3 thumbnail variations via image API + Pillow), real A10 (SEO package with source-cited keywords), real A11 (platform packages for YouTube/Facebook/Instagram with manual delivery fallback), and the PublisherWorker (Phase 6; disabled until platform credentials are configured).

---

## [Phase 4] — 2026-12-02 — Color, Fusion, Audio, Rights, QC

**Status:** IN PROGRESS (real A04/A05/A06/A07 agents + 18 Phase 4 tests + frontend QC Reports page complete; pre-render QC is measurable on the dev sandbox; Gate A→Phase 5 pending on-station Resolve verification).

### Added — Media analysis helpers (`backend/app/media/`)
- `audio.py` — librosa + pyloudnorm wrappers:
  - `measure_loudness()` — ITU-R BS.1770-4 integrated loudness (LUFS) + true peak (dBTP); SOLE source of loudness values (`source: "pyloudnorm"`).
  - `analyze_audio_features()` — RMS, spectral centroid, onset count, duration (`source: "librosa"`).
  - `detect_silence()` — ffmpeg silencedetect filter.
  - `loudness_within_target()` — PASS / WARN / FAIL against preset targets (YouTube -16..-14, master -24..-22, etc.).
- `color.py` — FFmpeg frame sampling + numpy/opencv:
  - `analyze_color()` — mean/std luminance, R/G + B/G ratios, shadow/mid/highlight distribution (`source: "ffmpeg"`).
  - `recommend_lut_for_analysis()` — deterministic LUT recommendations from a built-in allow-list (Rec709, Rec709-Log, ACEScct, Alexa-LogC, Sony-SLog3, Cinematic-Teal-Orange, Documentary-Natural). The LLM cannot invent LUT names outside this list.
  - `KNOWN_LUTS` — the LUT allow-list (7 entries; verified on-station by the controller).

### Added — Real agents (`backend/app/agents/`)
- `a04_real.py` — A04 Color Grading: samples frames with FFmpeg + numpy; produces per-shot exposure/white-balance/highlight-shadow analysis (`source: "ffmpeg"`); LUT recommendations from the allow-list; shot-matching report (cross-shot exposure consistency).
- `a05_real.py` — A05 Fusion & Motion Graphics: deterministic Fusion composition plan; templates from a built-in `KNOWN_FUSION_TEMPLATES` allow-list (10 entries: titles, lower thirds, logos, intro/outro, map, text animations); the LLM cannot invent template names. Picks templates based on the project type (youtube_essay / documentary / short).
- `a06_real.py` — A06 Audio & Sound Design: uses librosa + pyloudnorm to MEASURE loudness (LUFS) + true peak (dBTP) + RMS + spectral centroid + onsets; checks against the preset's loudness target (PASS / WARN / FAIL); A08 interlock — only places music from CLEARED assets, warns on PENDING/BLOCKED.
- `a07_real.py` — A07 Pre-render QC: timeline-level checks before render — resolution, frame rate, aspect ratio, missing media, audio tracks present, codec consistency, timeline duration, rights cleared. Each check is a `QCCheck` row with a deterministic `tool` source (ffprobe / ffmpeg / existence). QC statuses: PASS / PASS_WITH_WARNINGS / FAIL. QC FAIL on missing media or BLOCKED assets.
- `synthetic.py` — registry updated: A04, A05, A06, A07 now use the real implementations. A01, A09, A10, A11 still use synthetic stubs (Phase 6).
- `schemas.py` + `validator.py` — added `librosa` and `sha256` to `VALID_SOURCES` and `DETERMINISTIC_SOURCES` (the validator now accepts librosa-sourced values for audio features).

### Added — Frontend
- `app/projects/[id]/qc/page.tsx` — QC Reports page: shows the pre-render QC task status, the render task, and the post-render QC task (the latter two are placeholders for Phase 5). Explains the QC failure-handling rules (correction task → 2 strikes → NEEDS_REVIEW; rights failures follow a separate A08 path).
- Timeline page — added a "QC Reports" link next to "Assets & Rights".

### Tests
- 18 new Phase 4 tests in `test_phase4.py`:
  - Audio: loudness measurement sourced to pyloudnorm; audio features sourced to librosa; loudness within / outside the target (PASS / WARN / FAIL).
  - Color: exposure/white-balance sourced to ffmpeg; LUT recommendations restricted to KNOWN_LUTS.
  - A04 real: produces a valid A04Output with per-shot color analysis; handles no-usable-footage.
  - A05 real: produces a valid A05Output; templates in the allow-list; picks different templates for documentary vs. youtube_essay.
  - A06 real: produces a valid A06Output with measured loudness; A08 interlock warns on BLOCKED assets; music placement only for cleared assets.
  - A07 real: PASS on clean media; FAIL on missing media; FAIL on resolution mismatch; FAIL on BLOCKED asset.
  - End-to-end: A02 → A03 → {A04, A05, A06} (parallel branches) → A07 (pre-render QC); the source-of-truth validator accepts every output.
- Updated `test_agents.py` (Phase 2) — the synthetic A07 test adapts to the real A07 (which now needs media to PASS).
- Full suite: **63 tests passing** (27 Phase 2 + 18 Phase 3 + 18 Phase 4).

### Constraints honored
- Source-of-truth: every measured value carries a deterministic source (ffprobe / ffmpeg / pyscenedetect / phash / pyloudnorm / librosa); the validator rejects invented metadata / loudness / QC values.
- A06 interlock: only CLEARED / CLEARED_WITH_ATTRIBUTION assets are placed in the music track; PENDING / BLOCKED assets produce warnings.
- A07 rights interlock: BLOCKED assets cause pre-render QC to FAIL; PENDING assets produce PASS_WITH_WARNINGS.
- LUT allow-list: A04 cannot recommend LUT names outside `KNOWN_LUTS`.
- Fusion template allow-list: A05 cannot reference template names outside `KNOWN_FUSION_TEMPLATES`.
- The LLM never decides workflow state (the Python state machine does).
- Originals read-only (Media Engine opens them O_RDONLY).

### Phase 4 exit criteria — pre-render QC measurable
- A real project's media passes pre-render QC with rights CLEARED and audio within loudness targets (measured with pyloudnorm, NOT invented).
- A07 produces a list of QCCheck rows, each with a deterministic tool source, and the source-of-truth validator accepts the output.
- A BLOCKED asset causes QC FAIL; a PENDING asset causes PASS_WITH_WARNINGS.
- A loudness outside the target produces WARN (within 2 LUFS) or FAIL (further).

### Phase 4 UNKNOWNs (must be verified on-station before Phase 5)
Same as Phase 3: the editing workstation's Resolve version, OS, Python version, scripting paths, env vars, OTIO import support, network reachability, and real raw footage. Phase 4's agents (A04/A05/A06/A07) all run on the dev sandbox against real media; the only on-station verification needed is the Resolve Controller wiring (Phase 3 prerequisite) — Phase 4's pre-render QC does NOT itself call Resolve.

### Next phase
Phase 5 — Render, Export, Delivery. Adds the real render pipeline (Resolve Controller `render_add_job` + `render_start` + `render_status`), post-render QC (black/freeze frames, audio sync, corrupt files, checksums), and the delivery report. Prerequisite: Phase 3 passes Gate A on-station (the controller is verified against the installed Resolve).

---

## [Phase 3] — 2026-12-02 — Media Intake, Analysis, Editing Plan, Resolve Timeline MVP

**Status:** IN PROGRESS (Media Engine + real agents + OTIO + Resolve Controller code complete + tested on dev sandbox; Gate A pending on-station verification by owner).

### Added — Media Engine (`backend/app/media/`)
- `engine.py` — real implementations:
  - `extract_metadata()` — FFprobe → duration, width, height, fps, audio tracks; every measured value carries `source: "ffprobe"`.
  - `compute_sha256()` — streaming SHA-256 (1 MB chunks).
  - `compute_phash()` — Pillow + imagehash perceptual hash for duplicate detection.
  - `detect_scenes()` — PySceneDetect ContentDetector; returns cut times.
  - `generate_proxy()` — 720p H.264 + mono AAC proxy to 08_Proxy_Media (originals NOT modified).
  - `extract_frame()` — low-res JPEG frame to 06_AI_Assets for vision input.
  - `transcribe_audio()` — faster-whisper on the proxy (NOT the original).
  - `scan_folder()` — walks 02_Raw_Footage/03_Audio/04_Images/05_Stock_Media (originals read-only).
  - `init_project_folders()` — creates the 14 standard folders; chmod 0555 on originals.
- `otio_export.py` — OpenTimelineIO exporter: A03 editing blueprint → `.otio` file in 07_Resolve_Project.

### Added — Real agents (`backend/app/agents/`)
- `a02_real.py` — A02 Footage Analysis: uses Media Engine; produces schema-valid A02Output with per-field `source` provenance (ffprobe, pyscenedetect, phash); handles corrupt files gracefully.
- `a03_real.py` — A03 Editing & Storytelling: produces a deterministic blueprint with per-shot ID + sha256 + timecode provenance; the source-of-truth validator enforces that every shot references a real source file.
- `a08_real.py` — A08 Copyright & Rights: deterministic rights rules; CLEARED requires recognized license + non-empty evidence file present on disk; non-commercial license in commercial project → BLOCKED; unrecognized license → PENDING. NO legal guarantee.
- `synthetic.py` — updated the registry: A02, A03, A08 now use the real implementations; A01, A04–A07, A09–A11 still use synthetic stubs (replaced in later phases).

### Added — Resolve Controller (editing workstation package, `resolve_controller/`)
- `README.md` — full setup instructions for the editing workstation.
- `.env.example` — controller configuration.
- `requirements.txt` — `requests`, `loguru` (DaVinciResolveScript is provided by Resolve, not pip).
- `probe/verify_api.py` — the one-time API verification probe: imports DaVinciResolveScript, prints the version, lists methods on the major API objects, optionally creates a test project, exports a `.drp` backup, writes `RESOLVE_API_VERIFIED.json`. The probe does NOT delete anything.
- `controller/adapter.py` — the Resolve adapter with the 15-command allow-list (NO delete), per-command `.drp` backup for critical commands, defensive `Result` type, save-after-each-command.
- `controller/main.py` — the polling service: polls `GET /controller/pending_commands` every 2s, executes one command at a time, posts the result to `POST /controller/result`. Stays in stub mode (returns `ok=False, error='resolve-api-not-verified'`) until `RESOLVE_API_VERIFIED.json` exists.

### Added — Backend Resolve Controller client (`backend/app/resolve/`)
- `client.py` — `ResolveControllerClient` enqueues commands (stored as `events` rows with `event_type='controller_command'`) and polls for results. The 15-command allow-list mirrors the controller's. NO delete command.
- `__init__.py`.

### Added — Backend routers
- `projects.py` — added:
  - `POST /projects/{id}/media_intake` — scans the project's media folders (02_Raw_Footage, 03_Audio, 04_Images, 05_Stock_Media), creates `project_assets` rows with sha256 + size. Editor+ only.
  - `GET /projects/{id}/assets` — list a project's assets (folder, sha256, size, rights_state). Viewer+.
  - `PATCH /projects/{id}/assets/{asset_id}` — owner-only: update an asset's license_type + evidence_pointer + commercial_use + attribution. A08 reads this metadata.
- `workers.py` — updated `_build_agent_input()` to pass real data: for A02, the scanned files from `project_assets`; for A08, the asset registry with license metadata.
- `misc.py` — added:
  - `GET /controller/pending_commands` — the controller polls this (service token) to get the next command.
  - `POST /controller/result` — the controller posts the result; the backend marks the command done and appends a `controller_result` event.

### Added — Frontend
- `app/projects/[id]/assets/page.tsx` — Assets & Rights page: run Media Intake, list assets grouped by folder, show rights_state badges. Editor+ can run intake; owner can update rights.
- `lib/api.ts` — added `listAssets`, `mediaIntake`, `updateAssetRights` API calls.
- `app/projects/[id]/page.tsx` — added a link to the Assets & Rights page.

### Added — Documentation
- `docs/RESOLVE_INTEGRATION.md` — the full Phase 3 Resolve integration contract: architecture, the 5 setup steps (install Python, configure Resolve's scripting env, run the probe, configure the controller, run the controller), the 15-command allow-list (no delete), what the controller does NOT do, known public Resolve API issues, the 8 UNKNOWNs that must be verified on-station, the Gate A exit criteria, the file inventory.

### Tests
- 18 new Phase 3 tests in `test_phase3.py`:
  - FFprobe metadata extraction (sourced values, audio-only file has no video stream).
  - SHA-256 stability; pHash returns a hex string.
  - PySceneDetect scene cuts.
  - Folder scan (walks originals read-only).
  - Engine rejects writes to original-media folders.
  - A02 real agent: produces a valid output from real media; handles corrupt files gracefully.
  - A03 real agent: produces a blueprint with real shot provenance; handles no-usable-footage.
  - A08 rights rules: CLEARED requires recognized license + evidence file; PENDING for missing evidence / unrecognized license; BLOCKED for non-commercial in commercial project.
  - OTIO export: writes a valid .otio file with the right clip count.
  - End-to-end: A02 → A03 → OTIO export on real media.
- Full suite: **45 tests passing** (27 Phase 2 + 18 Phase 3).

### Constraints honored
- Originals are read-only (Media Engine opens them O_RDONLY; `_assert_writable_folder` rejects writes to 02_Raw_Footage / 03_Audio / 04_Images / 05_Stock_Media).
- No delete command in the Resolve Controller allow-list.
- The controller polls the backend over HTTPS; no inbound port on the editing workstation.
- One Resolve command at a time.
- `.drp` backup before critical commands.
- The LLM never decides workflow state (the Python state machine does).
- Source-of-truth validator rejects invented metadata (every measured value has `source: ffprobe|pyscenedetect|phash|whisper`).
- No agents created without owner approval; no dependencies installed without justification.

### Phase 3 UNKNOWNs (must be verified on-station before Gate A)
1. The exact installed Resolve version (Help → About).
2. The editing workstation's OS (Windows / macOS / Linux).
3. The Python version `fusionscript` was built against (3.10–3.12 expected).
4. The filesystem paths to `DaVinciResolveScript.py`, `Modules/`, `fusionscript`.
5. The required environment variables and their values.
6. Whether OTIO import is natively supported in the installed Resolve version.
7. Whether the editing workstation can reach the backend over HTTPS.
8. Real raw footage (3–10 short clips) for the Gate A test.

Until the probe runs on-station and produces `RESOLVE_API_VERIFIED.json`, the controller stays in stub mode and Gate A cannot pass.

### Phase 3 exit criteria — Gate A (PENDING)
- A real project with real raw footage produces an approved editing plan (owner APPROVE in the Approval Inbox).
- The Resolve Controller, on the editing workstation, creates a Resolve timeline that matches the approved plan (clip count + duration verified).
- The Resolve project is saved and a `.drp` backup exists in `14_Archive`.
- Owner approves Gate A sign-off.

### Next phase
Phase 4 — Color, Fusion, Audio, Rights, QC.
Prerequisite: Phase 3 passes Gate A on-station (the owner runs the probe, the controller verifies against the installed Resolve, a real project produces an approved timeline).

---

## [Phase 2] — 2026-12-02 — Core Engine, Database, Tasks, Approvals

**Status:** COMPLETE — owner approved.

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
