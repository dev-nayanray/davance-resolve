"""Resolve Controller — main polling service.

Runs on the editing workstation. Polls the backend for commands over HTTPS
using a service token. One command at a time. Allow-listed only.

Configuration via env vars (see .env.example):
  BACKEND_URL                 — the backend's HTTPS URL
  CONTROLLER_SERVICE_TOKEN    — must match the backend's token
  POLL_INTERVAL_SECONDS       — default 2
  PROJECT_ROOT                — the editing workstation's project root
  RESOLVE_API_VERIFIED_PATH   — default ./RESOLVE_API_VERIFIED.json

Run with:  python -m controller.main
"""
