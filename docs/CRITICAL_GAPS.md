# Critical Gaps — After Task 10

**Date:** 2026-12-04
**Baseline:** `9f05ebd60314b2c633eba92d33a13d67676b2d02`

Resolved Task 10 code gaps are not repeated here. The remaining gaps are
external verification, deployment, credential, or owner-decision items.

## P0 — Resolve workstation acceptance NOT VERIFIED

No passing `RESOLVE_API_VERIFIED.json` from a real Resolve Studio 20
workstation is in the repository. The probe and adapter now fail closed, but
the following still require on-station evidence:

- DaVinciResolveScript import and Studio 20 identification.
- Disposable project creation and previous-project restoration.
- Media import and OTIO timeline import/read-back.
- Marker creation/read-back.
- Project save and non-empty `.drp` backup.
- Render queue add/start/status/cancel and output verification.
- Render settings keys/values and `StartRendering` job-ID semantics.

Until this passes, Resolve integration must not be described as
production-ready.

## P0 — Real-project gates NOT VERIFIED

- Gate A: raw footage → analysis → approved plan → verified Resolve timeline.
- Gate B: post-production → QC → verified Resolve render → owner approval →
  delivery.
- Gate C: three real projects plus failure drills on the editing workstation
  and production storage topology.

Mock-render integration tests do not satisfy these gates.

## P0 — Deployment runtime NOT VERIFIED

- HTTPS reverse-proxy deployment has not been verified end to end.
- Docker Compose service startup/health has not been verified in this
  environment because Docker is unavailable locally. CI validates Compose
  configuration syntax/interpolation only.
- Shared media/project storage between backend, worker, dashboard, and
  Resolve workstation must be verified with real paths and permissions.
- Production backup/restore operations need a scheduled, monitored procedure;
  CI verifies PostgreSQL dump/restore mechanics only.

## P1 — Platform publishing credentials NOT VERIFIED

PublisherWorker adapters exist, but no real platform account verification is
recorded. Remaining items include YouTube API audit/public-upload status,
Facebook permissions, Instagram public-media-URL requirements, token refresh,
and failure/retry behavior against live APIs. Manual delivery remains the
verified fallback path in code/tests.

## P1 — Provider verification

Real LLM and image-generation providers, budgets, rate limits, and failure
behavior are not verified by the mock-provider test suite. Keyword search
volume data must remain labeled estimated/unverified unless a real source is
configured and verified.

## P1 — Security and product limitations

- Dashboard access/refresh tokens are stored in `localStorage`, not HttpOnly
  cookies.
- Rate limiting is in-memory and therefore per-process.
- Fusion has stage-completion validation but no separate owner approval gate.
- Dashboard proxy preview is not wired, although proxy generation exists.
- No Playwright browser test suite exists.
- Redis is provisioned but workflow execution does not currently use it;
  Redis availability is not evidence of queue integration.
- Separate `shots` and `media_files` tables remain an owner design decision;
  current data is stored in JSONB/project assets.

## Stop condition

Do not start additional product features without a new audit and owner
approval. The next step is external verification, not feature expansion.
