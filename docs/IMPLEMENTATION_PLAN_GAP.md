# IMPLEMENTATION PLAN — Gap Closure (Proposal Alignment)

**Date:** 2026-12-02
**Status:** Awaiting owner approval before starting.
**Scope:** Close the 7 real gaps (A–G) identified in `GAP_ANALYSIS.md` to bring the implementation into full alignment with the owner's "Proposal Review & Development Plan (No n8n)".
**Prerequisite:** Owner approves this plan + answers (or accepts defaults for) the 8 open questions in GAP_ANALYSIS.md §6.

---

## 1. Plan summary

| Gap | Title | Effort | Touches |
|---|---|---|---|
| A | `final_color` + `final_audio` owner gates | ~1 day | stages.py, machine.py, models.py, dashboard, e2e, tests |
| B | Split THUMBNAIL_SEO into THUMBNAIL + SEO stages | ~0.5 day | stages.py, e2e, tests |
| C | Expand the Resolve capability matrix (API/file-based/manual-assisted) | ~0.5 day | docs/RESOLVE_INTEGRATION.md, adapter.py |
| D | ffmpeg audio clean-up pipeline | ~1 day | new audio_cleanup.py, adapter.py, A06 |
| E | Proxy preview after each stage | ~1 day | adapter.py (render_proxy), routers, frontend |
| F | Test clips with known defects | ~0.5 day | _fixtures.py, test_phase5.py |
| G | AI-content disclosure flag | ~0.5 day | a08_real.py, a11_real.py, schemas.py |
| | **Total** | **~5 days** | |

Gap H (Resolve Controller timeline screenshot) is OPTIONAL and skipped — pyautogui is brittle and the owner can add it later if desired.

---

## 2. Phase GC1 — Gap A: `final_color` + `final_audio` owner gates

### 2.1 What changes
- Insert `COLOR_APPROVAL` (new stage 9) after `COLOR` (stage 8). It's an owner gate (no agent); the owner must APPROVE the color plan before FUSION/AUDIO/FINAL_RIGHTS_REVIEW can proceed.
- Insert `AUDIO_APPROVAL` (new stage 11) after `AUDIO` (stage 10). Same: owner must APPROVE the audio mix plan before FINAL_RIGHTS_REVIEW.
- The pipeline goes from 21 stages → 23 stages.
- The existing stages 9–21 shift down by 2.

### 2.2 New pipeline (23 stages)
```
01 PROJECT_INTAKE
02 MEDIA_SCAN
03 RIGHTS_INTAKE
04 FOOTAGE_ANALYSIS
05 EDITING_PLAN
06 EDITING_PLAN_APPROVAL  (gate)
07 RESOLVE_TIMELINE
08 COLOR
09 COLOR_APPROVAL          (gate — NEW)
10 FUSION
11 AUDIO
12 AUDIO_APPROVAL          (gate — NEW)
13 FINAL_RIGHTS_REVIEW     (self-gate)
14 PRE_RENDER_QC
15 RENDER
16 POST_RENDER_QC
17 FINAL_RENDER_APPROVAL   (gate)
18 THUMBNAIL                (A09 — split from old stage 16)
19 SEO                      (A10 — split from old stage 16)
20 SOCIAL_PUBLISHING_PACKAGE
21 PACKAGE_APPROVAL         (gate)
22 PUBLISH_APPROVAL         (gate)
23 PUBLISHING_OR_MANUAL
24 FINAL_DELIVERY
```
(This shows 24 because Gap B also splits THUMBNAIL_SEO into 18+19. Without Gap B, it would be 23.)

### 2.3 Files touched
- `app/workflow/stages.py` — add COLOR_APPROVAL + AUDIO_APPROVAL to the enum, the STAGE_AGENTS map (no agents), the STAGE_DEPENDENCIES map, the APPROVAL_GATES map.
- `app/workflow/machine.py` — the gate logic already handles non-self-gates; no change needed beyond the stage definitions.
- `app/db/models.py` — add `COLOR_GRADE` and `AUDIO_MIX` to the `ApprovalType` enum (they already exist!).
- `scripts/run_e2e_project.py` — add the two new approval steps.
- `app/tests/test_workflow.py` — update the stage-number references.
- Frontend `app/projects/[id]/page.tsx` — the stage labels (STAGE_LABELS) add the two new gates.

### 2.4 Exit criteria
- The 23-stage pipeline runs end-to-end in the e2e harness with the two new gates.
- The owner can APPROVE / REQUEST_CHANGES / REJECT at the color and audio gates.
- All existing tests pass (with updated stage numbers).

---

## 3. Phase GC2 — Gap B: Split THUMBNAIL_SEO into THUMBNAIL + SEO

### 3.1 What changes
- Replace stage 16 (THUMBNAIL_SEO, A09+A10) with two stages:
  - `THUMBNAIL` (A09) — depends on FINAL_RENDER_APPROVAL.
  - `SEO` (A10) — depends on FINAL_RENDER_APPROVAL.
- Both run in parallel (the engine already parallelizes stages with no inter-dependency).
- `SOCIAL_PUBLISHING_PACKAGE` (A11) depends on BOTH THUMBNAIL and SEO.

### 3.2 Files touched
- `app/workflow/stages.py` — split THUMBNAIL_SEO into THUMBNAIL + SEO.
- `scripts/run_e2e_project.py` — run A09 and A10 as separate stages.
- `app/tests/test_phase6.py` — update the end-to-end test.
- Frontend — the Timeline page shows the two stages separately.

### 3.3 Exit criteria
- A09 and A10 run as separate stages (visible in the Timeline page).
- The owner can request changes to THUMBNAIL without re-running SEO, and vice versa.

---

## 4. Phase GC3 — Gap C: Expand the Resolve capability matrix

### 4.1 What changes
- Restructure `docs/RESOLVE_INTEGRATION.md`'s capability table into 3 explicit categories:
  - **API** (fully automatable): open_project, create_project, save_project, import_media, create_bin, import_otio, create_timeline_from_clips, add_marker, apply_lut, render_add_job, render_start, render_status, export_drp, close_project.
  - **File-based** (done outside Resolve, then imported): audio clean-up (afftdn + loudnorm on copies), proxy generation (ffmpeg), OTIO/FCPXML timeline import.
  - **Manual-assisted** (agent writes markers + a checklist; the editor finishes in Resolve): audio mix + music ducking + Fairlight FX, transitions / J-cuts / L-cuts / speed ramps, color windows + tracking + secondaries.
- Add the new file-based commands to `resolve_controller/controller/adapter.py`'s allow-list: `audio_cleanup` (ffmpeg), `render_proxy` (ffmpeg).

### 4.2 Files touched
- `docs/RESOLVE_INTEGRATION.md` — restructure the capability table.
- `resolve_controller/controller/adapter.py` — add `audio_cleanup` + `render_proxy` commands (both are file-based ffmpeg, not Resolve API calls).

### 4.3 Exit criteria
- The capability matrix in the docs explicitly categorizes each operation.
- The controller has the two new file-based commands.

---

## 5. Phase GC4 — Gap D: ffmpeg audio clean-up pipeline

### 5.1 What changes
- New `app/media/audio_cleanup.py`:
  - `cleanup_audio(input_path, output_path)`: runs `ffmpeg -i input -af afftdn=nf=-25, loudnorm=I=-16:TP=-1.5:LRA=11 output` on a COPY in `03_Audio/processed/`.
  - The original is NOT modified (the output goes to a new path).
- New controller command `audio_cleanup` (file-based): takes the input + output paths, runs the ffmpeg clean-up, returns the output path.
- A06's mix plan references the processed audio files (when the owner approves the clean-up).

### 5.2 Files touched
- New `app/media/audio_cleanup.py`.
- `resolve_controller/controller/adapter.py` — add the `audio_cleanup` handler.
- `app/agents/a06_real.py` — the mix plan references the processed audio path.
- `app/tests/test_phase4.py` — add a test for the audio clean-up.

### 5.3 Exit criteria
- The audio clean-up produces a real .wav file with reduced noise + normalized loudness.
- The original file is not modified.
- A06's plan references the processed file.

---

## 6. Phase GC5 — Gap E: Proxy preview after each stage

### 6.1 What changes
- New controller command `render_proxy` (file-based ffmpeg): renders a 720p H.264 proxy of the current timeline to `08_Proxy_Media/`.
- The controller runs this after the timeline, color, and audio stages (the owner can preview in the browser).
- New backend endpoint `GET /projects/{id}/proxy?stage=timeline|color|audio` — serves the proxy MP4.
- Frontend: the Timeline + Approvals pages show a `<video>` player for the latest proxy.

### 6.2 Files touched
- `resolve_controller/controller/adapter.py` — add the `render_proxy` handler (ffmpeg).
- `app/routers/projects.py` — add the `GET /projects/{id}/proxy` endpoint.
- Frontend `app/projects/[id]/page.tsx` + `app/approvals/page.tsx` — add a `<video>` player.
- `scripts/run_e2e_project.py` — call render_proxy after stages 7, 8, 10.
- `app/tests/test_phase5.py` — add a test for the proxy.

### 6.3 Exit criteria
- After the timeline/color/audio stages, a 720p proxy MP4 exists in `08_Proxy_Media/`.
- The dashboard can play it in a `<video>` element.

---

## 7. Phase GC6 — Gap F: Test clips with known defects

### 7.1 What changes
- `app/tests/_fixtures.py` — add 3 new defect clips:
  - `defect_black.mp4` — a clip with 1s of black frames inserted in the middle.
  - `defect_loud.mp4` — a clip with audio at -10 LUFS (too loud; YouTube target is -14 to -16).
  - `defect_async.mp4` — a clip with a 3-frame (0.1s at 30fps) audio offset.
- `app/tests/test_phase5.py` — add 3 tests:
  - `test_post_render_qc_detects_black_frames` — the black_frames check fires on `defect_black.mp4`.
  - `test_post_render_qc_detects_loud_audio` — the loudness_within_target check fires on `defect_loud.mp4`.
  - `test_post_render_qc_detects_audio_sync_drift` — the audio_sync check fires on `defect_async.mp4`.

### 7.2 Files touched
- `app/tests/_fixtures.py` — add the 3 defect-clip generators (ffmpeg).
- `app/tests/test_phase5.py` — add the 3 tests.

### 7.3 Exit criteria
- Each defect clip triggers the expected QC check (black_frames, loudness, audio_sync).
- All existing tests still pass.

---

## 8. Phase GC7 — Gap G: AI-content disclosure flag

### 8.1 What changes
- `app/agents/schemas.py` — add `ai_generated: bool` to the `AssetRights` model (A08's output).
- `app/agents/a08_real.py` — set `ai_generated=True` for assets in `06_AI_Assets` (the folder for AI-generated content).
- `app/agents/a11_real.py` — when any asset in the rights report is `ai_generated=True`, set the platform's AI-content disclosure flag:
  - YouTube: `self_disclosure_altered_content = True` in the metadata.
  - Facebook / Instagram: include "AI-generated content" in the caption.
- `app/tests/test_phase6.py` — add a test that A11 sets the disclosure flag when A08 marks an asset as AI-generated.

### 8.2 Files touched
- `app/agents/schemas.py` — add `ai_generated` to `AssetRights`.
- `app/agents/a08_real.py` — set the flag.
- `app/agents/a11_real.py` — read the flag + set the disclosure.
- `app/tests/test_phase6.py` — add the test.

### 8.3 Exit criteria
- When A08 marks an asset as AI-generated, A11's platform packages include the disclosure flag.
- The manual delivery README mentions the disclosure requirement.

---

## 9. Order of implementation

1. **GC1 (Gap A)** — the color + audio gates (foundation for the other gaps).
2. **GC2 (Gap B)** — split THUMBNAIL_SEO (small, clean change).
3. **GC6 (Gap F)** — test clips with defects (independent; can be done anytime).
4. **GC7 (Gap G)** — AI-content disclosure (independent; small).
5. **GC3 (Gap C)** — expand the capability matrix (documentation + 2 new controller commands).
6. **GC4 (Gap D)** — ffmpeg audio clean-up (uses one of the new commands from GC3).
7. **GC5 (Gap E)** — proxy preview (uses the other new command from GC3; touches the frontend).

---

## 10. Testing

After all 7 gaps are closed:
- Run the full test suite: `pytest app/tests/ -q` — expect ~110+ tests (102 existing + ~8 new).
- Run the e2e harness: `python -m scripts.run_e2e_project` — expect all 24 stages to complete.
- Push to GitHub.

---

## 11. What does NOT change

- The 11-table database schema (no new tables; the new gates use the existing `approvals` + `tasks` tables).
- The 11 agents (A01–A11) — no new agents.
- The Resolve Controller's polling architecture.
- The PublisherWorker's separate-service architecture.
- The source-of-truth validator + the hard rules (LLM never invents values, originals read-only, etc.).
- The 102 existing tests (only stage-number references update).

---

## 12. Owner approval

I will NOT start implementing until the owner:
1. Approves this plan (reply "approved" or "go").
2. Answers (or accepts the defaults for) the 8 open questions in GAP_ANALYSIS.md §6.

The 8 open questions with my proposed defaults:
- Q1 (product name): keep "Davance Resolve" for now.
- Q2 (multi-tenant): single-owner.
- Q3 (LLM + image model): mock for dev; owner configures real for production.
- Q4 (editor in the loop): manual-assisted for audio mix + transitions.
- Q5 (Phase 1 audit): n/a (already done).
- Q6 (edit workstation OS + storage): both documented; owner confirms on-station.
- Q7 (platforms at launch): all 3 (YouTube + Facebook + Instagram) with manual delivery fallback.
- Q8 (keyword data source): "web_lookup" with "Estimated — verify with a real keyword tool".

Reply with "approved" (and any different answers to Q1–Q8) to start.
