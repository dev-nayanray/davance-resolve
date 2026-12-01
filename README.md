# Davance Resolve with AI Assistant

A professional AI-assisted video production platform that integrates with DaVinci Resolve Studio 20. The system manages the complete workflow from project creation and raw footage intake to editing, post-production, quality control, export, thumbnail, SEO, and publishing package — with deterministic workflow gates, owner approval at every critical step, and measurable (never invented) technical metadata.

> **Status:** Phase 1 (Existing System Audit) complete and approved. Phase 2 (Core Engine, Database, Tasks, Approvals) in progress.
> **Owner has final creative and publishing control.** The LLM never decides workflow state; the deterministic Python state machine does.

---

## Documentation

| Document | Purpose |
|---|---|
| [docs/EXISTING_SYSTEM_AUDIT.md](docs/EXISTING_SYSTEM_AUDIT.md) | Phase 1 audit: workspace state, environment, Reuse/Modify/Replace decisions, findings |
| [docs/AGENT_INVENTORY.md](docs/AGENT_INVENTORY.md) | Phase 1: all 11 agents (A01–A11) with role, schema, tools, permissions, approval gates |
| [docs/INTEGRATION_REPORT.md](docs/INTEGRATION_REPORT.md) | Phase 1: 18 integrations, Resolve Controller contract, n8n→Python mapping, DB schema |
| [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) | Phase 1: 7-phase roadmap, Gate A/B/C, repo structure, testing strategy |
| [docs/pdf/](docs/pdf/) | Archived owner design document (source spec) |

Phase 2+ documentation (`ARCHITECTURE.md`, `API_DOCUMENTATION.md`, `WORKFLOW_DOCUMENTATION.md`, `RESOLVE_INTEGRATION.md`, `TESTING.md`) is added as each phase ships.

---

## Architecture (summary)

```
Owner Dashboard (Next.js)
  → FastAPI Backend
  → Python Workflow Orchestrator (deterministic state machine)
  → Task Queue (Redis + Dramatiq)
  → Specialist Agents (11 roles, shared LLM client)
  → PostgreSQL 16
  → Local Media Engine (FFmpeg/FFprobe/PySceneDetect/Whisper/pHash/pyloudnorm)
  → Resolve Controller (editing workstation, HTTPS polling)
  → DaVinci Resolve Studio 20
  → QC, Export, Approval, Delivery
```

**No n8n.** The 9 n8n workflows from the original concept are replaced by a custom Python orchestrator that enforces gates and task order deterministically.

---

## Tech stack

- **Backend:** Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Dramatiq + Redis
- **Database:** PostgreSQL 16 (JSONB for agent outputs)
- **Frontend:** Next.js + React + TypeScript + Tailwind
- **Media:** FFmpeg, FFprobe, PySceneDetect, Whisper, pHash, pyloudnorm
- **Resolve:** DaVinciResolveScript on the editing workstation
- **AI:** Shared LLM client with structured JSON output + vision
- **Deployment:** Docker Compose
- **Testing:** pytest, Playwright, lint, type-check

---

## Roadmap

| Phase | Title | Status | Exit gate |
|---|---|---|---|
| 1 | Audit and Setup | COMPLETE | Owner approved Phase 1 docs |
| 2 | Core Engine, Database, Tasks, Approvals | IN PROGRESS | Engine runs end-to-end on synthetic project |
| 3 | Media Intake, Analysis, Editing Plan, Resolve Timeline | — | Gate A: approved plan + correct timeline |
| 4 | Color, Fusion, Audio, Rights, QC | — | Pre-render QC passes with rights CLEARED |
| 5 | Render, Export, Delivery | — | Gate B: render + QC + approval + delivery report |
| 6 | Thumbnail, SEO, Social Publishing | — | 3 thumbnails + source-cited SEO + platform packages |
| 7 | Final Testing | — | Gate C: 3 projects + failure drills recover |

See [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) for the full plan.

---

## Quick start (Phase 2, when available)

```bash
# Clone
git clone https://github.com/dev-nayanray/davance-resolve-ai-assistant.git
cd davance-resolve-ai-assistant

# Copy env template and edit
cp .env.example .env

# Start Postgres + Redis + backend + workers + frontend
docker compose up -d

# Run database migrations
docker compose exec backend alembic upgrade head

# Open the dashboard
open http://localhost:3000
```

---

## Security rules (hard constraints)

- Original media is read-only after intake (chmod 0444). No agent writes to `02_Raw_Footage`.
- The Resolve Controller has no delete command in its allow-list. It runs one Resolve command at a time and takes a `.drp` backup before every critical operation.
- The editing workstation polls the backend over HTTPS with a service token. No inbound port is exposed on the workstation.
- Secrets (LLM API key, platform OAuth credentials) live in the PublisherWorker and LLM client only; never in logs, never in agent outputs, never in the database.
- The LLM never decides workflow state. The Python state machine is the only thing that transitions task state.
- AI never invents media metadata, license evidence, technical QC values, or keyword search volumes. Every "fact" field carries a `source` provenance; unverified values are labeled UNKNOWN.
- Only the owner role can approve or publish. Editors can execute and fix tasks; viewers are read-only; service accounts are restricted to controller/worker endpoints.

---

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

Proprietary — owned by the project owner. All rights reserved.
