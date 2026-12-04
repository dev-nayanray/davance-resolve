# FEATURE IMPLEMENTATION MATRIX

**Date:** 2026-12-04
**Legend:** ✅ Implemented + tested | ⚠️ Partially implemented | 🔴 Stub/Unimplemented | ❌ Disconnected | ❓ Unverified (needs on-station)

| # | Feature | Status | Files | Test evidence | Missing / Notes |
|---|---|---|---|---|---|
| 1 | Project creation (stage 1) | ✅ | `machine.py:create_project` | `test_workflow.py::test_create_project` | — |
| 2 | Media intake (scan folders) | ✅ | `engine.py:scan_folder`, `routers/projects.py:media_intake` | `test_phase3.py::test_scan_folder` | — |
| 3 | Rights intake (stage 3) | ✅ | `a08_real.py` | `test_phase3.py::test_a08_*` | — |
| 4 | Footage analysis (stage 4) | ✅ | `a02_real.py`, `engine.py` | `test_phase3.py::test_a02_real_*` | — |
| 5 | Editing plan (stage 5) | ✅ | `a03_real.py` | `test_phase3.py::test_a03_real_*`, `test_llm.py` | LLM produces hook_text |
| 6 | Editing plan approval gate (stage 6) | ✅ | `machine.py:record_approval` | `test_workflow.py::test_approval_gate_*` | — |
| 7 | Resolve timeline (stage 7) | ❓ | `resolve_controller/adapter.py:_h_import_otio` | No test (no Resolve) | Stub mode until probe runs |
| 8 | Color grading (stage 8) | ✅ | `a04_real.py`, `color.py` | `test_phase4.py::test_a04_*` | LUT from allow-list |
| 9 | Color approval gate (stage 9) | ✅ | `stages.py:COLOR_APPROVAL` | E2E smoke test | — |
| 10 | Fusion (stage 10) | ⚠️ | `a05_real.py` | `test_phase4.py::test_a05_*` | Deterministic templates only; no LLM; not verified in Resolve |
| 11 | Audio (stage 11) | ✅ | `a06_real.py`, `audio.py` | `test_phase4.py::test_a06_*` | pyloudnorm measured; A08 interlock |
| 12 | Audio approval gate (stage 12) | ✅ | `stages.py:AUDIO_APPROVAL` | E2E smoke test | — |
| 13 | Final rights review (stage 13) | ✅ | `a08_real.py` (self-gate) | E2E smoke test | — |
| 14 | Pre-render QC (stage 14) | ✅ | `a07_real.py` | `test_phase4.py::test_a07_*` | 8 checks |
| 15 | Render (stage 15) | ⚠️ | `render/dispatcher.py`, `mock_renderer.py` | `test_phase5.py` | Mock renderer only; production path enqueues but never polls result |
| 16 | Post-render QC (stage 16) | ✅ | `post_render_qc.py`, `a07_post_render.py` | `test_phase5.py` | 13 checks |
| 17 | Final render approval gate (stage 17) | ✅ | `machine.py:record_approval` | E2E smoke test | — |
| 18 | Thumbnail (stage 18) | ✅ | `a09_real.py`, `image_gen.py` | `test_phase6.py::test_a09_*` | 3 variations; Pillow mock |
| 19 | SEO (stage 19) | ✅ | `a10_real.py` | `test_phase6.py::test_a10_*` | Keyword volumes labeled Estimated |
| 20 | Social publishing package (stage 20) | ✅ | `a11_real.py` | `test_phase6.py::test_a11_*` | Manual delivery zip works |
| 21 | Package approval gate (stage 21) | ✅ | `machine.py:record_approval` | E2E smoke test | — |
| 22 | Publish approval gate (stage 22) | ✅ | `machine.py:record_approval` | E2E smoke test | — |
| 23 | Publishing / manual delivery (stage 23) | ✅ | `routers/publishing.py` | `test_phase6.py` | Manual delivery only |
| 24 | Final delivery (stage 24) | ✅ | `run_e2e_project.py` | E2E smoke test | Delivery report PDF |
| 25 | LLM client — mock | ✅ | `ai/client.py:MockLLMProvider` | `test_llm.py` (10 tests) | — |
| 26 | LLM client — OpenAI | ✅ | `ai/client.py:OpenAILLMProvider` | `test_openai_provider.py` (9 tests) | Mocked httpx; no real API call |
| 27 | LLM wired to A01 | ✅ | `synthetic.py:A01Synthetic` | `test_llm.py::test_a01_*` | — |
| 28 | LLM wired to A02 | ✅ | `a02_real.py` | `test_llm.py::test_a02_*` | Best-shot score |
| 29 | LLM wired to A03 | ✅ | `a03_real.py` | `test_llm.py::test_a03_*` | Hook text, roles, pacing |
| 30 | LLM wired to A04 | ✅ | `a04_real.py` | `test_llm.py::test_a04_*` | LUT selection |
| 31 | LLM wired to A09 | ✅ | `a09_real.py` | `test_llm.py::test_a09_*` | Concepts + text |
| 32 | LLM wired to A10 | ✅ | `a10_real.py` | `test_llm.py::test_a10_*` | Titles + description |
| 33 | YouTube publish | 🔴 | `publisher_worker/platforms.py` | `test_phase6.py::test_publisher_worker_stubs` | Stub returns error even with credentials |
| 34 | Facebook publish | 🔴 | `publisher_worker/platforms.py` | Same as above | Same |
| 35 | Instagram publish | 🔴 | `publisher_worker/platforms.py` | Same as above | Same |
| 36 | Manual delivery | ✅ | `a11_real.py:_build_manual_delivery` | `test_phase6.py::test_a11_real_*` | Zip with video+thumb+metadata+README |
| 37 | OTIO export | ✅ | `media/otio_export.py` | `test_phase3.py::test_otio_*` | Not verified in Resolve |
| 38 | Audio cleanup | ✅ | `media/audio_cleanup.py` | `test_gap_closure.py` | ffmpeg afftdn+loudnorm |
| 39 | Proxy preview | ⚠️ | `controller/adapter.py:_h_render_proxy` | `test_gap_closure.py` | ffmpeg command tested; not wired to dashboard `<video>` |
| 40 | Resolve Controller probe | ❓ | `resolve_controller/probe/verify_api.py` | No test | Never run on-station |
| 41 | Dramatiq workers | ❌ | `docker-compose.yml:78` | — | `dramatiq app.agents.synthetic` has NO actors defined; command will fail |
| 42 | Worker claim/complete/fail | ✅ | `routers/workers.py` | `test_workflow.py` | REST polling pattern (not Dramatiq) |
| 43 | `_build_agent_input` for A04-A11 | ⚠️ | `routers/workers.py:_build_agent_input` | — | Only passes media_inventory + editing_plan; does NOT pass rights_report, color_plan, render_file_path, thumbnails, seo_package |
| 44 | Reaper (zombie cleanup) | ✅ | `workflow/reaper.py` | `test_phase7.py::test_drill_02` | — |
| 45 | Backup + restore | ✅ | `test_phase7.py::test_drill_08` | SQLite copy tested | pg_dump not tested (no Postgres) |
| 46 | Frontend build | 🔴 | `frontend/` | — | Never compiled; no package-lock.json |
| 47 | Alembic migration | ⚠️ | `alembic/versions/0001_initial.py` | — | Creates 11 tables; includes color_grade+audio_mix; stage numbers are ints (no enum) |
| 48 | Rate limiting | 🔴 | — | — | Not implemented |
| 49 | AI-content disclosure | ✅ | `a08_real.py`, `a11_real.py` | `test_phase6.py::test_a11_sets_ai_disclosure_*` | — |
| 50 | Delivery report (PDF) | ✅ | `render/delivery_report.py` | `test_phase5.py::test_delivery_report_*` | reportlab |
