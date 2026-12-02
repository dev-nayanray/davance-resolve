# PublisherWorker — the ONLY component with platform API credentials

This package is a separate service that runs as its own Docker Compose
container (disabled by default; uncommented in `docker-compose.yml` when the
owner configures platform credentials). It is the ONLY component that has
access to YouTube / Facebook / Instagram API credentials.

## Architecture

```
+-----------------------------+         HTTPS         +-------------------+
|  PublisherWorker (this pkg) |  -------------------  |  Platform APIs    |
|  - Loads creds from secret  |                       |  YouTube Data v3  |
|    mount at startup         |  ← never logs creds →  |  Facebook Graph   |
|  - Consumes `publish` tasks |                       |  Instagram Graph  |
|    only after Publish       |                       +-------------------+
|    Approval is recorded     |
+-----------------------------+
```

## Hard rules (from the system prompt)

- The PublisherWorker is the ONLY component with platform API credentials.
- Credentials are loaded from a secret mount at startup and NEVER logged.
- Publishing NEVER happens without explicit owner Publish Approval.
- A11 (the agent) prepares packages but has NO platform API access.
- Manual delivery is a first-class path: the owner can download the
  manual delivery zip and upload manually when platform API access is
  unavailable (satisfies Gate B without publishing).
- The PublisherWorker is DISABLED by default in docker-compose.yml. The
  owner uncomments it and sets the platform OAuth env vars when ready.

## Configuration

Copy `.env.example` to `.env` and edit:

```
BACKEND_URL=https://your-backend.example.com
CONTROLLER_SERVICE_TOKEN=<must match the backend's token>
POLL_INTERVAL_SECONDS=5

# Platform credentials — load these from a Docker secret, NOT from .env in prod.
YOUTUBE_CLIENT_ID=...
YOUTUBE_CLIENT_SECRET=...
YOUTUBE_REFRESH_TOKEN=...
FACEBOOK_APP_ID=...
FACEBOOK_APP_SECRET=...
FACEBOOK_PAGE_ACCESS_TOKEN=...
INSTAGRAM_BUSINESS_ACCOUNT_ID=...
```

## Running

```bash
cd publisher_worker
python -m worker.main
```

The worker:
1. Polls the backend for `publish` tasks (gated by Publish Approval).
2. For each task, picks up the platform package from the A11 output.
3. Calls the platform API (YouTube Data API / Facebook Graph / Instagram Graph).
4. Records the `publications` row (publish_status='published' on success,
   'failed' on error, with retry up to 3 times then NEEDS_REVIEW).

## Status

Phase 6: the PublisherWorker is a code-complete stub — the polling loop and
the publication-row recording are implemented, but the actual platform API
calls return `error: 'platform-API-not-configured'` until the owner provides
credentials. This is intentional: manual delivery satisfies Gate B; the
PublisherWorker can be enabled later when the owner is ready.
