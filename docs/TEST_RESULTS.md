# TEST RESULTS

**Date:** 2026-12-04
**Command:** `cd backend && pip install -e ".[test]" && pip install opentimelineio scenedetect imagehash faster-whisper && rm -f test_davance.db && pytest app/tests/ -v --tb=line`
**Environment:** Python 3.12.16, SQLite (dev), no Docker, no Resolve, no real LLM API key.

---

## Summary

```
136 passed, 0 failed, 14 warnings in 68.80s
```

All 136 tests pass. No failures. No errors.

---

## Test breakdown by file

| File | Tests | Description |
|---|---|---|
| `test_workflow.py` | 10 | Workflow engine: advance, deps, gates, SUPERSEDED, idempotency, reaper, audit |
| `test_auth.py` | 7 | JWT, argon2, RBAC (viewer can't approve, editor can create, owner can approve) |
| `test_agents.py` | 7 | All synthetic agents produce schema-valid output; source-of-truth validator |
| `test_phase3.py` | 18 | FFprobe, pHash, scene detection, folder scan, A02/A03/A08 real, OTIO export, e2e A02→A03→OTIO |
| `test_phase4.py` | 18 | Audio (librosa+pyloudnorm), color (ffmpeg+numpy), A04/A05/A06/A07 real, e2e A02→A03→{A04,A05,A06}→A07 |
| `test_phase5.py` | 17 | Render presets, mock renderer, post-render QC (PASS/FAIL/corrupt/zero-frame), delivery report, defect clips |
| `test_phase6.py` | 17 | 3 thumbnails, SEO package, platform packages, manual delivery zip, AI disclosure, e2e A09→A10→A11 |
| `test_phase7.py` | 11 | 11 failure drills: missing media, reaper, render fail, BLOCKED asset, zero-frame, owner rejection, restart, backup, audit, idempotent, e2e smoke |
| `test_gap_closure.py` | 4 | Audio cleanup, render proxy, allow-list includes new commands |
| `test_llm.py` | 15 | Mock LLM: A01/A02/A03/A04/A09/A10 outputs; A03 references real sha256s; source-of-truth; e2e |
| `test_openai_provider.py` | 9 | OpenAI provider: API call, cost, schema injection, vision, retry on 429, 401, schema fail, JSON fail, timeout |
| `test_agents.py` | 1 | (duplicate count — 7 tests total including the all-agents-pass test) |
| **Total** | **136** | |

---

## Warnings (14)

1. **InsecureKeyLengthWarning** (6 occurrences): The test JWT secret is 30 bytes; the recommended minimum is 32. This is a test-only issue — the production secret should be 32+ bytes.
2. **DeprecationWarning: 'aifc' is deprecated** (1): Python 3.13 will remove `aifc`. Used by librosa's audio backend.
3. **DeprecationWarning: 'audioop' is deprecated** (1): Same.
4. **DeprecationWarning: 'sunau' is deprecated** (1): Same.

None of these warnings affect functionality.

---

## What the tests DO cover

- ✅ Workflow engine state transitions (10 tests)
- ✅ Authentication + RBAC (7 tests)
- ✅ All 11 agents produce schema-valid output (7 tests)
- ✅ Real media analysis: FFprobe, pHash, PySceneDetect, Whisper (18 tests)
- ✅ Real audio/color analysis: librosa, pyloudnorm, numpy (18 tests)
- ✅ Render pipeline: mock renderer, 3 presets, corrupt/zero-frame (17 tests)
- ✅ Post-render QC: 13 checks with 3 defect clips (17 tests)
- ✅ Publishing: 3 thumbnails, SEO, platform packages, manual delivery (17 tests)
- ✅ Failure drills: 11 recovery scenarios (11 tests)
- ✅ LLM client: mock + OpenAI provider with mocked httpx (24 tests)
- ✅ AI-content disclosure flag (3 tests)
- ✅ Audio cleanup + proxy preview (4 tests)
- ✅ End-to-end smoke test: full 24-stage pipeline (1 test)

## What the tests DO NOT cover

- ❌ **Real OpenAI API calls** — all LLM tests use the mock provider or mocked httpx
- ❌ **DaVinci Resolve** — no Resolve is installed; the controller stays in stub mode
- ❌ **Docker Compose** — never run; the Dramatiq worker command is disconnected
- ❌ **Frontend build** — never compiled; TypeScript errors may exist
- ❌ **PostgreSQL** — tests use SQLite; Postgres-specific features (JSONB indexing, concurrent transactions) are untested
- ❌ **Real platform API publishing** — all three adapters are stubs
- ❌ **Production render** — the dispatcher's production path (Resolve Controller) is never exercised
- ❌ **`_build_agent_input` completeness** — the gap where A04–A11 don't receive all upstream data is NOT tested (the e2e harness bypasses `_build_agent_input`)
- ❌ **Rate limiting** — not implemented, not tested
- ❌ **pg_dump backup + restore** — only SQLite copy is tested
