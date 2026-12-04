# Feature Implementation Matrix — Task 10

**Date:** 2026-12-04
**Baseline:** `9f05ebd60314b2c633eba92d33a13d67676b2d02`

Status meanings: **Implemented** = code path exists; **Mock/SQLite tested** =
not external verification; **CI gated** = automated job exists;
**NOT VERIFIED** = requires workstation/account/deployment evidence.

| Area | Status | Evidence / limitation |
|---|---|---|
| 24-stage workflow, 7 gates | Implemented, tested | Deterministic state machine; approval type/version validation |
| Worker claiming/heartbeat/health/shutdown | Implemented, tested | Claim tokens, independent heartbeat sessions, freshness markers |
| Reaper recovery | Implemented, tested | Conditional recovery, backoff, recovery limit |
| Shared A01–A11 input builder | Implemented, tested | HTTP and in-process paths share one builder |
| Stage-aware execution | Implemented, integration tested | Timeline/render/post-QC/publishing/final delivery dispatch by stage |
| Media analysis/rights/color/Fusion/audio | Implemented, mock/SQLite tested | Real media fixtures; provider/workstation behavior not verified |
| Pre/post-render QC | Implemented, tested | FFprobe/FFmpeg/pyloudnorm/SHA-256 checks; detector errors fail closed |
| Mock render | Implemented, integration tested | Explicit mock mode; not Resolve evidence |
| Production Resolve render lifecycle | Implemented, fake-controller tested | Ack/job/status/cancel/timeout/disconnect handling; workstation NOT VERIFIED |
| Resolve command outbox | Implemented, tested | Atomic claim, lease, exact result, idempotency |
| Resolve adapter identity/backup/save | Implemented, fake-Resolve tested | Fail-closed; real Resolve NOT VERIFIED |
| Resolve acceptance probe | Implemented, fake-Resolve tested | Verified file only on full PASS; real workstation NOT VERIFIED |
| PostgreSQL schema/migrations | Implemented, CI gated | Alembic head `0004_schema_consistency`; SQLite cycle verified locally |
| PostgreSQL integration | CI gated | JSONB, concurrency, rollback, recovery, backup/restore tests |
| Redis | Provisioned, connectivity CI gated | Workflow execution does not depend on Redis |
| GitHub CI | Implemented | Backend, database, frontend, Compose/workflow/secret jobs |
| Frontend dashboard | Implemented, lint/type/build tested | No Playwright suite; tokens in localStorage |
| Thumbnail/SEO/platform packages | Implemented, integration tested | Three thumbnails, SEO package, manual ZIP |
| PublisherWorker adapters | Implemented, credential-unverified | Live platform APIs NOT VERIFIED |
| Manual delivery/final delivery | Implemented, integration tested | Delivery ZIP/PDF generated in mock path |
| HTTPS/Compose runtime | Configured, NOT VERIFIED | CI validates Compose config only |
| Real LLM/image providers | Implemented paths, NOT VERIFIED | Mock provider is default in tests |
