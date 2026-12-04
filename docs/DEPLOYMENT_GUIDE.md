# DEPLOYMENT GUIDE

**Date:** 2026-12-04

## Prerequisites

1. A server with Docker + Docker Compose installed.
2. An editing workstation with DaVinci Resolve Studio 20 (separate machine).
3. A domain name + SSL certificate (for HTTPS via a reverse proxy).

## Step 1: Generate secrets

```bash
# Generate strong secrets (32+ bytes each):
python -c "import secrets; print('JWT_SECRET=' + secrets.token_hex(32))"
python -c "import secrets; print('CONTROLLER_SERVICE_TOKEN=' + secrets.token_urlsafe(48))"
python -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(32))"
```

## Step 2: Create .env

```bash
cp .env.example .env
# Edit .env with the generated secrets:
# - POSTGRES_PASSWORD
# - JWT_SECRET
# - CONTROLLER_SERVICE_TOKEN
# - LLM_PROVIDER + LLM_API_KEY (when ready)
# - CORS_ORIGINS (your domain)
```

## Step 3: Start the stack

```bash
docker compose up -d
# Verify:
docker compose ps  # all services should be "healthy"
docker compose logs backend  # check for startup errors
```

## Step 4: Seed the database

```bash
docker compose exec backend python -m scripts.seed
# Creates the dev owner (owner@example.com / changeme) + 11 agent configs.
# CHANGE THE OWNER PASSWORD after first login.
```

## Step 5: Configure HTTPS (reverse proxy)

Install Caddy or Traefik as a reverse proxy in front of the backend:

```caddyfile
# Caddyfile example
your-domain.com {
    reverse_proxy localhost:8000
}
app.your-domain.com {
    reverse_proxy localhost:3000
}
```

## Step 6: Set up the Resolve Controller (editing workstation)

```bash
# On the editing workstation:
git clone https://github.com/dev-nayanray/davance-resolve.git
cd davance-resolve/resolve_controller
pip install -r requirements.txt
cp .env.example .env
# Edit .env: BACKEND_URL=https://your-domain.com, CONTROLLER_SERVICE_TOKEN=<same as backend>

# Set Resolve scripting env vars (see docs/RESOLVE_INTEGRATION.md).

# Run the probe:
python -m probe.verify_api --test-clip /path/to/clip.mp4

# Start the controller:
python -m controller.main
```

## Step 7: Backups

### Database backup (nightly cron)
```bash
# Add to crontab:
0 2 * * * docker compose exec -T postgres pg_dump -U davance davance | gzip > /backups/davance_$(date +\%Y\%m\%d).sql.gz
```

### Restore
```bash
gunzip < /backups/davance_20261204.sql.gz | docker compose exec -T postgres psql -U davance davance
```

### Project backups (.drp)
The Resolve Controller automatically creates .drp backups before critical operations in `14_Archive/`.

## Step 8: Monitoring

- Backend health: `GET https://your-domain.com/health`
- Backend readiness: `GET https://your-domain.com/health/ready`
- Dashboard: `https://app.your-domain.com`
- Agent settings: `https://app.your-domain.com/settings`
- Error monitoring: `https://app.your-domain.com/errors`
