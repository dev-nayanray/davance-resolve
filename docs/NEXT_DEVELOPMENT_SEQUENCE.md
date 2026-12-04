# Next Development Sequence — After Task 10

**Date:** 2026-12-04

Task 10 stops here. Do not start additional product features without a new
audit and owner approval.

## External verification sequence

1. **Resolve workstation acceptance**
   - Install/configure Resolve Studio 20 scripting.
   - Run `probe.verify_api` with a disposable clip and OTIO timeline.
   - Record the structured acceptance report and any render-settings fixes.
   - Only a full PASS may produce `RESOLVE_API_VERIFIED.json`.

2. **Gate A — timeline verification**
   - Run one real project from raw footage through approved editing plan.
   - Verify Resolve project/timeline identity, media relinking, OTIO import,
     markers, save, and `.drp` backup on production storage.

3. **Gate B — render/delivery verification**
   - Run color/Fusion/audio/rights/QC through a real Resolve render.
   - Verify job acknowledgement, progress, cancellation, timeout/disconnect
     recovery, output metadata/checksum, post-QC, approval, and delivery.

4. **Deployment verification**
   - Start the full Compose stack on the target host.
   - Verify service health, shared project storage, HTTPS reverse proxy, CORS,
     backups, restore, logs, and secret rotation.

5. **Gate C — production readiness**
   - Complete three real projects.
   - Run failure drills: worker crash, controller disconnect, Resolve restart,
     database/Redis outage, invalid media, blocked rights, render timeout.
   - Verify no duplicate artifacts/exports/publications.

6. **Platform/provider verification**
   - Verify YouTube/Facebook/Instagram credentials, permissions, audits, and
     token refresh, or formally retain manual delivery only.
   - Verify real LLM/image providers, budgets, and rate limits if enabled.

## Only after verification

Re-audit production readiness with the workstation, deployment, real-project,
and credential evidence. Product changes such as a Fusion approval gate,
proxy preview UI, Playwright suite, HttpOnly-cookie auth, Redis-backed queue,
or separate shots/media tables require owner approval and a scoped task.
