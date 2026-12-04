# Current System Audit — Task 10 Reconciliation

**Date:** 2026-12-04
**Repository:** https://github.com/dev-nayanray/davance-resolve
**Audited baseline:** `9f05ebd60314b2c633eba92d33a13d67676b2d02`
**Scope:** Task 10 production integration closure on top of that baseline. The
final Task 10 commit SHA is recorded in the development report and CI evidence;
a commit cannot literally contain its own final SHA.

## Verdict

The system is **not production-ready yet**. Task 10 closes the known worker,
shared-input, render-lifecycle, PostgreSQL/CI, integration-test, and Resolve
fail-closed tooling gaps in code, but Resolve Studio 20 workstation acceptance,
real-project verification, platform credential verification, HTTPS deployment,
and Compose runtime verification remain external gates.

## Architecture

- FastAPI backend with a deterministic Python workflow state machine.
- 24 workflow stages, 11 logical agents, and seven owner approval gates.
- Next.js 16 dashboard.
- PostgreSQL 16 in production; SQLite remains supported for fast unit tests.
- Redis 7 is provisioned in Compose/CI, but workflow execution is currently
  database-driven and does not depend on Redis.
- Resolve Controller runs separately on the editing workstation and polls the
  backend over HTTPS.
- PublisherWorker is separate and disabled by default; manual delivery is a
  first-class path.

## Workflow and worker reliability

- Task claiming is a conditional database update. Each attempt receives a
  unique claim token.
- Heartbeat, completion, failure, and release verify the active claim token.
- Long-running agents/rendering heartbeat from independent database sessions.
- Worker and reaper health markers are JSON documents validated for service,
  identity, state, PID, and freshness. Mere file existence is not healthy.
- SIGTERM/SIGINT stop new claims, allow a configurable grace period, then
  conditionally release the current claim.
- The reaper conditionally recovers stale/null-heartbeat claims, applies
  backoff, bounds recoveries, and reconciles pending downstream work.
- Retry failures use configured exponential backoff through `available_at`.
- Domain-invalid outputs (QC FAIL, blocked/pending final rights, no usable
  media, empty editing plan, skipped audio, incomplete package) do not create
  downstream work.
- Approval recording validates project, artifact ownership, exact artifact
  version, gate state, and approval type. Identical concurrent approvals are
  idempotent. Package approval cannot satisfy publish approval.

## Shared agent inputs and stage execution

`backend/app/agents/input_builder.py` is the single input builder for the
in-process worker and HTTP worker endpoints. It provides canonical project
identity/paths, complete asset inventory, latest valid upstream artifacts,
rights-intake and final-rights reports, editing/color/Fusion/audio plans,
QC reports, verified render metadata, thumbnails, SEO/platform packages, and
artifact provenance.

Stale, superseded/correction, invalid, wrong-agent, non-current, or
unapproved gated artifacts are omitted and required-input validation fails
before execution. Execution is stage-aware: Resolve Timeline, Render,
Post-render QC, Publishing/Manual Delivery, and Final Delivery no longer
rerun generic A01/A07/A11 behavior.

## Render and Resolve command lifecycle

- Mock and Resolve rendering are explicitly separated by `RENDER_MODE`.
- Production dispatch validates approved editing/color/audio artifacts,
  Fusion completion, final-rights clearance, pre-render QC, project root, and
  exports path containment.
- Render rows have lifecycle status, idempotency key, Resolve job ID,
  progress, error, approved artifact refs, command IDs, and timestamps.
- Production rendering waits for `render_add_job` acknowledgement and job ID
  before `render_start`, polls normalized `render_status`, handles progress,
  disconnects, timeout, cancellation, and ambiguous acknowledgement loss
  without blindly duplicating add/start.
- A render becomes `COMPLETED` only after output existence/stability, FFprobe
  metadata, preset dimension/FPS verification, and SHA-256 calculation.
  Empty checksum or zero-size output can never complete.
- Controller commands use the `controller_commands` outbox with atomic claim,
  lease, claim token, attempt count, idempotency, and exact result correlation.
  Events remain append-only audit records.
- Expired read-only commands may requeue. Expired claimed mutating commands
  become `EXPIRED` because execution outcome is ambiguous.
- The Resolve adapter fails closed on invalid acceptance reports, missing
  project/timeline identity, critical backup failure, and save failure.
- The workstation probe writes `RESOLVE_API_VERIFIED.json` only after all
  required Resolve Studio 20 checks pass.

## Database

Tables: `users`, `projects`, `project_assets`, `tasks`, `agent_configs`,
`agent_outputs`, `approvals`, `renders`, `publications`, `errors`, `events`,
and `controller_commands`.

Alembic migrations:

1. `0001_initial`
2. `0002_add_project_paths`
3. `0003_task10_reliability`
4. `0004_schema_consistency`

PostgreSQL JSONB, uniqueness, concurrent claiming/approvals, rollback,
worker recovery, reconnection, append-only events, and backup/restore are
covered by PostgreSQL-marked tests in CI. SQLite migration
upgrade/check/downgrade/re-upgrade was verified locally.

Separate `shots` and `media_files` tables do not exist; shot/media metadata is
stored in agent-output JSONB and `project_assets.metadata_json`. This remains
a design decision to revisit only with owner approval.

## Frontend and publishing

- Frontend lockfile is committed; Docker and CI use `npm ci`.
- Next.js 16 lint uses ESLint flat config directly, not `next lint`.
- Compose sets `BACKEND_URL=http://backend:8000` for the frontend proxy.
- Platform adapters exist in PublisherWorker, but real YouTube/Facebook/
  Instagram credentials and API audits are **NOT VERIFIED**.
- Dashboard tokens are stored in `localStorage`; this is a known security
  limitation, not HttpOnly-cookie authentication.
- Proxy generation exists, but dashboard proxy preview is not wired.
- No Playwright frontend test suite exists yet.

## Verification status

See `docs/TEST_RESULTS.md` for exact commands and evidence. Mock rendering,
SQLite tests, fake Resolve objects, and fake controller clients are not
workstation or platform verification.
