# Changelog

All notable changes to the Davance Resolve with AI Assistant project are documented here.
The system is built phase by phase; each phase has an exit gate that must pass (and be owner-approved) before the next phase begins.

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

### Constraints honored during audit
- No agents created.
- No dependencies installed.
- No workflows modified.
- No Resolve operations attempted.
- No credentials exposed (the platform-managed `.env` `DATABASE_URL` is excluded from the repo).
- Unverifiable information marked UNKNOWN (44 occurrences across the four documents).

### Next phase
Phase 2 — Core Engine, Database, Tasks, Approvals. Prerequisites for Phase 2 (owner decisions):
1. Task queue: Dramatiq (recommended) vs Celery.
2. LLM provider + model + API key (or approval to start with a mock provider in Phase 2).
3. Project-owned Postgres in Docker Compose (recommended) vs platform-managed DATABASE_URL.
4. Editing workstation availability for the Phase 3 Resolve verification probe (date TBD).
5. Optional: 2FA on Owner-role logins (default off).
