# Test Results — Task 10

**Date:** 2026-12-04
**Baseline:** `9f05ebd60314b2c633eba92d33a13d67676b2d02`

This document distinguishes local evidence, CI-gated evidence, mock/fake
tests, and external systems that remain NOT VERIFIED.

## Baseline before Task 10

- Declared-dependency backend import failed because `email_validator` was
  missing.
- After supplementing undeclared packages, pytest collected 367 tests.
- Full supplemented suite: **366 passed, 1 failed, 15 warnings**. The failure
  was `ModuleNotFoundError: No module named 'fitz'`.
- The prior claim of 367 passed was therefore not reproduced as a clean
  declared-dependency run.

## Local Task 10 evidence

### Backend targeted tests

```bash
cd backend
python -m pytest app/tests/test_task10_reliability.py -q
python -m pytest app/tests/test_production_integration.py -q
python -m pytest app/tests/test_resolve_integration.py -q
```

Results recorded during implementation:

- Task 10 reliability: 11 passed, 1 initially failed on an over-broad
  artifact-provenance assertion for stage 1; assertion corrected.
- Production integration: **6 passed**.
- Resolve integration: **22 passed** after probe tests were added.
- Worker/workflow targeted regression set: **8 passed** after aligning tests
  with valid production inputs and claim ownership.

### Full backend suite

```bash
cd backend
python -m pytest app/tests -m "not postgres" -q --tb=short -p no:cacheprovider
```

Result: **392 passed, 7 deselected, 16 warnings in 443.21s**.

PostgreSQL-marked tests are excluded from the SQLite run and must pass in the
database CI job.

### Migration cycle

```bash
cd backend
DATABASE_URL=sqlite:////tmp/davance_migration_test.db alembic upgrade head
DATABASE_URL=sqlite:////tmp/davance_migration_test.db alembic check
DATABASE_URL=sqlite:////tmp/davance_migration_test.db alembic downgrade base
DATABASE_URL=sqlite:////tmp/davance_migration_test.db alembic upgrade head
```

Result: **PASS**, including `alembic check` with no new upgrade operations.

### Frontend

```bash
cd frontend
npm ci
npm run lint
npm run type-check
npm run build
```

Result: **PASS** locally with Node 24; CI uses Node 22 LTS. Next.js 16.5.0
production build completed.

### Static checks

```bash
cd backend
python -m ruff check app scripts ../resolve_controller
python -c "import app.main"
```

Result: **PASS** (`All checks passed`; backend import PASS).

## CI-gated evidence

`.github/workflows/ci.yml` defines:

- Backend: Python 3.12, FFmpeg, Ruff, import smoke test, non-Postgres tests
  with coverage artifact.
- Database: PostgreSQL 16, Redis 7, Alembic upgrade/check/downgrade/re-upgrade,
  PostgreSQL-marked tests, full backend suite against PostgreSQL.
- Frontend: Node 22, `npm ci`, ESLint, TypeScript, Next.js build.
- Repository: Compose config validation, actionlint, gitleaks secret scan.

GitHub CI result for the final Task 10 commit is recorded in the development report after push; this document is part of that commit and cannot contain its own CI result.

## NOT VERIFIED

- Real Resolve Studio 20 workstation acceptance.
- Real Resolve timeline/render/cancel behavior.
- Docker Compose runtime startup/health on target host.
- HTTPS deployment.
- Live YouTube/Facebook/Instagram publishing.
- Real LLM/image provider behavior.
- Three real projects and production failure drills.

Mock rendering, SQLite tests, fake Resolve objects, and fake controller
clients must not be reported as external verification.
