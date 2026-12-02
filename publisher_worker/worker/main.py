"""PublisherWorker main — polls the backend for `publish` tasks.

The PublisherWorker is a separate service (its own Docker Compose container,
disabled by default). It polls the backend for tasks that have passed Publish
Approval (workflow stage 19 = APPROVED) and have a `publish` command
enqueued (the workflow engine enqueues it after the owner's Publish Approval).

The worker:
  1. Loads platform credentials from the environment (set from a Docker
     secret in production; NEVER logged).
  2. Polls `GET /publishing/pending` (service-token auth) every 5s.
  3. For each pending task, picks up the platform package from A11's output.
  4. Calls the platform adapter (publish_to_youtube / _facebook / _instagram).
  5. Updates the `publications` row (publish_status='published' on success,
     'failed' on error, 3 retries then NEEDS_REVIEW).

Run with:  python -m worker.main
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import requests
from loguru import logger

# Add the parent dir to sys.path so `from worker.platforms import ...` works
# when run as `python -m worker.main` from the publisher_worker/ dir.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _config() -> dict:
    return {
        "backend_url": os.environ.get("BACKEND_URL", "http://localhost:8000").rstrip("/"),
        "service_token": os.environ.get("CONTROLLER_SERVICE_TOKEN", ""),
        "poll_interval": int(os.environ.get("POLL_INTERVAL_SECONDS", "5")),
    }


def _headers(token: str) -> dict:
    return {"X-Service-Token": token, "Content-Type": "application/json"}


def _fetch_pending(cfg: dict) -> list:
    """GET /publishing/pending. Returns the list of pending publish tasks."""
    try:
        resp = requests.get(
            f"{cfg['backend_url']}/publishing/pending",
            headers=_headers(cfg["service_token"]),
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json().get("tasks", [])
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"fetch pending failed: {exc!r}")
        return []


def _publish_one(cfg: dict, task: dict) -> bool:
    """Publish one task. Returns True on success."""
    from worker.platforms import publish as publish_to_platform

    platform = task.get("platform")
    package = task.get("package", {})
    video_file_path = task.get("video_file_path", "")
    thumbnail_path = task.get("thumbnail_path")
    project_id = task.get("project_id")
    publication_id = task.get("publication_id")

    logger.info(f"publishing to {platform} (project {project_id}, pub {publication_id})")
    result = publish_to_platform(platform, package, video_file_path, thumbnail_path)
    # Post the result back to the backend.
    try:
        requests.post(
            f"{cfg['backend_url']}/publishing/result",
            headers=_headers(cfg["service_token"]),
            json={
                "publication_id": publication_id,
                "ok": result.ok,
                "platform_video_id": result.platform_video_id,
                "error": result.error,
            },
            timeout=10,
        ).raise_for_status()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"post result failed: {exc!r}")
        return False
    if result.ok:
        logger.info(f"published to {platform}: video_id={result.platform_video_id}")
    else:
        logger.warning(f"publish to {platform} failed: {result.error}")
    return result.ok


def main() -> int:
    cfg = _config()
    if not cfg["service_token"]:
        logger.error("CONTROLLER_SERVICE_TOKEN not set; copy .env.example to .env")
        return 1
    logger.info(f"PublisherWorker starting (backend={cfg['backend_url']})")
    # Check which platforms have credentials configured (informational only).
    from worker.platforms import _has_credentials
    for platform in ("youtube", "facebook", "instagram"):
        if _has_credentials(platform):
            logger.info(f"  {platform}: credentials configured")
        else:
            logger.info(f"  {platform}: NOT configured (manual delivery path is available)")

    while True:
        tasks = _fetch_pending(cfg)
        for task in tasks:
            _publish_one(cfg, task)
        time.sleep(cfg["poll_interval"])


if __name__ == "__main__":
    sys.exit(main())
