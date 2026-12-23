# Phase 12 security review

Date: 2026-12-23. Branch `phase/12-optimization-deployment`. Scope:
- the backend API;
- the machine endpoints (Resolve controller, publisher);
- the production settings;
- the dependencies (Python and the dashboard);
- the public repository.

Each finding below is either fixed or listed, with its evidence.

## Summary

| Area | Result |
|---|---|
| Sign-in on every route | **Pass.** All 103 API operations were called with no credentials. 98 refuse (401/403). The other 5 are public on purpose (below). Checked by a test that fails if a new route is left open. |
| Machine endpoints (service token) | **Fixed.** The token was checked only inside the handler, after the request body had been read and validated, so a stranger got a validation error that showed the body's shape. It is now checked before anything else, and compared in constant time. |
| Signed preview links | **Pass.** A link with another file's path, a changed expiry, or an expired time is refused (403). |
| Production settings guard | **Improved.** It already refused placeholder or short secrets and SQLite. It now also refuses `*` in `CORS_ORIGINS` (the dashboard sends its sign-in cookie with cross-site requests) and `AUTH_COOKIE_SECURE=false`. |
| Python dependencies (`pip-audit`, 2.10.1, on `constraints.txt`) | **1 known vulnerability, not exposed:** Pillow 13.0.0, GHSA-rr9w-vmjp-9cg9: a crash in `ImageMath` integer divide or modulo of INT32_MIN by -1. No fixed release exists yet, and nothing in the code uses `ImageMath`. It is on the watch list in [MAINTENANCE.md](../../MAINTENANCE.md). |
| Dashboard dependencies (`npm audit`, official registry) | **Pass:** 0 vulnerabilities, production and development. |
| Secrets in the public repository | **Pass.** Every tracked file was scanned for API keys, private keys and tokens; the only match is a made-up key in a test of the log redaction. No private paths or personal details. |
| Existing protections, re-run | Passwords hashed with argon2; JWT with 32+ byte secrets in production; rate limiting; secrets redacted from logs; Docker Compose without hard-coded passwords, with the database unexposed, an internal network and health checks (`test_security.py`, all pass). |

## The five public routes

| Route | Why it is public |
|---|---|
| `GET /health`, `GET /health/ready` | For monitoring. They return no data. |
| `POST /auth/login`, `POST /auth/logout` | Signing in and out. |
| `GET /media/preview` | A signed, expiring link: the signature is the permission. It is given only after the access check, because a browser `<img>` cannot send the token. |

## Changes

- `backend/app/auth/service_token.py` (new): `require_service_token` runs as a dependency on the six machine
  endpoints, and the comparison uses `hmac.compare_digest`.
- `backend/app/routers/misc.py`, `publishing.py`: the dependency added; the old in-handler check now uses the same
  constant-time comparison.
- `backend/app/config.py`: the two production checks.
- Tests in `backend/app/tests/test_phase12.py`:
  - `test_every_route_refuses_a_request_without_credentials`;
  - `test_machine_endpoints_refuse_a_wrong_token_before_reading_the_body`;
  - `test_a_changed_or_expired_preview_link_is_refused`;
  - `test_production_refuses_open_cors_or_insecure_cookies`.

## Not covered (NOT VERIFIED)

- **HTTPS and the reverse proxy** on the Mac mini: the configuration is in DEPLOYMENT_GUIDE §4, but it was not tested
  on the target machine.
- **The Resolve controller's own machine** (its OS, firewall, who can reach it).
- **A penetration test by a third party.** This review is the project's own.
- **The Docker images:** their base-image packages were not scanned (Docker is not touched until the database is
  backed up; decision 1).

Logs: [logs/pip_audit.txt](logs/pip_audit.txt), [logs/npm_audit.txt](logs/npm_audit.txt).
