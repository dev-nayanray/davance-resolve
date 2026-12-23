# Deployment Guide — Task 10

**Date:** 2026-12-04
**Status:** Configuration is documented; target-host runtime is NOT VERIFIED.

## 1. Configure secrets

Copy `.env.example` to `.env` and set strong values for:

- `POSTGRES_PASSWORD`
- `JWT_SECRET` (at least 32 bytes)
- `CONTROLLER_SERVICE_TOKEN` (at least 32 characters)
- `LLM_API_KEY` if a real provider is enabled
- `CORS_ORIGINS` for the dashboard origin

Never commit `.env`. Production startup rejects placeholder JWT/controller
secrets and SQLite `DATABASE_URL`.

### AI provider and spending limit (Phase 5)

The default `LLM_PROVIDER=mock` costs nothing: agents and research use built-in rules. A paid provider
starts only when all three are set, and otherwise refuses with the reason:

- `LLM_API_KEY`
- `AI_MONTHLY_LIMIT_USD` above 0. Every call is estimated and reserved against this limit before it is sent;
  a call that would pass it is refused, and the step falls back to its rules with a warning. The Costs page
  shows the month's spending, failures and refusals.
- a known price for `LLM_MODEL`. The gpt-4o family is built in; for any other model set
  `LLM_PRICE_INPUT_PER_MTOK` and `LLM_PRICE_OUTPUT_PER_MTOK` (US dollars per million tokens).

### Research sources from Wikipedia (Phase 5)

`RESEARCH_WIKIPEDIA_ENABLED=false` by default. When `true`, editors can fetch an article as a research
source (free, no key; it records the page revision and its CC BY-SA licence). `RESEARCH_WIKIPEDIA_LANGUAGE`
picks the language edition (default `en`). Nothing else in research calls the internet.

### Proxy files (Phase 6)

`MEDIA_PROXIES_ENABLED=true` by default. The media scan writes a small H.264 proxy of each video into the
project's `08_Proxy_Media` folder (originals are only read) and the shot check reads the proxy, which is
faster. Proxies are reused and can be deleted at any time. Set `false` to save disk space; the shot check then
reads the originals.

## 2. Start Compose stack

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
docker compose logs backend worker reaper frontend
```

Services:

- PostgreSQL 16 and Redis 7 are internal-only.
- Backend runs Alembic migrations before Uvicorn.
- Worker and reaper use freshness-based JSON health markers.
- Frontend proxies `/api/*` to `BACKEND_URL=http://backend:8000`.
- Resolve Controller and PublisherWorker run separately and are not enabled
  by default in Compose.

CI validates Compose configuration only; verify actual startup/health on the
target host.

## 3. Bootstrap owner and agent configs

Set a strong owner password in the environment; it is never printed:

```bash
docker compose exec \
  -e OWNER_EMAIL=owner@example.com \
  -e OWNER_PASSWORD='replace-with-a-strong-password' \
  backend python -m scripts.seed
```

Without `OWNER_EMAIL` and `OWNER_PASSWORD`, the seed script only updates
agent configs.

## 4. HTTPS reverse proxy

Terminate HTTPS at Caddy/Traefik/nginx and proxy dashboard and backend
separately. Restrict direct backend/frontend ports at the host firewall where
possible, set `CORS_ORIGINS` to the dashboard HTTPS origin, and verify
controller polling over HTTPS from the workstation.

Example Caddy shape:

```caddyfile
api.example.com {
    reverse_proxy localhost:8000
}
app.example.com {
    reverse_proxy localhost:3000
}
```

This example has not been verified on the production host.

## 5. Resolve Controller workstation

Follow `resolve_controller/README.md`. In summary:

```bash
cd resolve_controller
pip install -r requirements.txt
cp .env.example .env
python -m probe.verify_api \
  --test-clip /path/to/short-clip.mp4 \
  --test-otio /path/to/timeline.otio \
  --archive-folder /path/to/project/14_Archive
python -m controller.main
```

Do not start production rendering until the probe passes on Resolve Studio
20 and writes `RESOLVE_API_VERIFIED.json`.

## 5b. Speech recognition (optional, free)

Subtitles need a transcript. Without one, the owner can give it on the Finish page. To have the worker time
transcripts itself, install the optional extra on the worker:

```bash
pip install ".[transcription]"   # faster-whisper; runs on the worker's CPU, sends nothing out
```

The model named by `WHISPER_MODEL` (default `small`, about 480 MB; `tiny` is about 75 MB and faster) is downloaded
once, on first use, into the Hugging Face cache of the user running the worker. FFmpeg must be on `PATH`, because it
decodes the audio. Recognition runs only on clips where speech was found and on narration.

## 6. Shared storage

Backend and worker share the Compose `project_data` volume at
`/data/projects`. Create project roots under that path (or replace the volume
with a bind-mounted NAS path). Dashboard downloads, backend, worker, and the
Resolve workstation must agree on project root paths and permissions for
media, exports, thumbnails, SEO packages, reports, and archives. Original-media folders must remain protected
from writes by processing code. Verify this with a real project before Gate A.

## 7. Backup and restore

Use the checked commands (Phase 3, with files since Phase 12). They write a manifest with every table's row count,
the schema version and every file's checksum:

```bash
cd backend
python -m scripts.backup --out /backups --with-media      # database + every project folder
python -m scripts.restore /backups/davance-YYYYMMDD-HHMMSS \
    --target-url postgresql+psycopg://davance@localhost:5432/davance_restored \
    --media-to /restore/projects                          # a NEW database and a NEW, empty folder
```

The restore never writes over data. It refuses a database that has tables, and a folder that has files. It then:
- points every stored path at the new folder;
- checks every file against its checksum;
- prints a report (`ok` only if every row, the schema and every file match).

Phase 12 ran this as a full drill: from a clean copy of the code, into a new database and folder, with the app
started on the restored copy (`docs/phases/phase-12/REPORT.md`). Stop the workers during a backup with
`--with-media`, so no file changes while it is copied. The schedule is in [MAINTENANCE.md](MAINTENANCE.md).

Resolve `.drp` backups are created before critical controller commands and
verified non-empty by the adapter, but workstation behavior remains
NOT VERIFIED until acceptance passes.

## 8. Monitoring

- Backend: `GET /health` and readiness endpoint if configured.
- Worker/reaper: Docker health status from freshness markers.
- Dashboard errors page and backend logs.
- PostgreSQL/Redis health checks in Compose.
- Controller heartbeat/command queue depth through backend controller
  endpoints.

Operational alerting is not implemented by Task 10.
