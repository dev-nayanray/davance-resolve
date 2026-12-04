"""Resolve Controller main — polls the backend and executes Resolve commands.

Run with:  python -m controller.main
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from loguru import logger


def _config() -> Dict[str, Any]:
    """Load configuration from env vars."""
    return {
        "backend_url": os.environ.get("BACKEND_URL", "http://localhost:8000").rstrip("/"),
        "service_token": os.environ.get("CONTROLLER_SERVICE_TOKEN", ""),
        "poll_interval": int(os.environ.get("POLL_INTERVAL_SECONDS", "2")),
        "project_root": os.environ.get("PROJECT_ROOT", ""),
        "verified_path": os.environ.get("RESOLVE_API_VERIFIED_PATH", "RESOLVE_API_VERIFIED.json"),
        "archive_folder": os.environ.get("ARCHIVE_FOLDER", os.path.join(os.environ.get("PROJECT_ROOT", "."), "14_Archive")),
    }


def _headers(token: str) -> Dict[str, str]:
    return {"X-Service-Token": token, "Content-Type": "application/json"}


def _fetch_pending(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """GET /controller/pending_commands. Returns the list of pending commands."""
    try:
        resp = requests.get(
            f"{cfg['backend_url']}/controller/pending_commands",
            headers=_headers(cfg["service_token"]),
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("commands", [])
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"fetch pending failed: {exc!r}")
        return []


def _post_result(cfg: Dict[str, Any], result_dict: Dict[str, Any]) -> bool:
    """POST /controller/result. Returns True on success."""
    try:
        resp = requests.post(
            f"{cfg['backend_url']}/controller/result",
            headers=_headers(cfg["service_token"]),
            json=result_dict,
            timeout=10,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"post result failed: {exc!r}")
        return False


def main() -> int:
    cfg = _config()
    if not cfg["service_token"]:
        logger.error("CONTROLLER_SERVICE_TOKEN not set; copy .env.example to .env and edit it")
        return 1

    logger.info(f"Resolve Controller starting (backend={cfg['backend_url']})")
    logger.info(f"verified path: {cfg['verified_path']}")
    logger.info(f"archive folder: {cfg['archive_folder']}")

    # Build the adapter. If RESOLVE_API_VERIFIED.json is missing, the adapter
    # stays in stub mode and every command returns ok=False with
    # 'resolve-api-not-verified' — the backend records the failure and the
    # owner is notified to run the probe.
    from controller.adapter import ResolveAdapter
    adapter = ResolveAdapter(
        verified_json_path=cfg["verified_path"],
        archive_folder=cfg["archive_folder"],
    )
    if not adapter.is_verified:
        logger.error(
            "Resolve API NOT verified. Run the probe first:\n"
            "    python -m probe.verify_api\n"
            "Then restart the controller. The controller will stay in stub mode "
            "until RESOLVE_API_VERIFIED.json exists."
        )
    else:
        if not adapter.connect():
            logger.error("cannot connect to Resolve — is Resolve running with a project open?")
            return 1
        logger.info(f"connected to Resolve {adapter.resolve_version}")

    # Main loop.
    consecutive_errors = 0
    max_consecutive_errors = 5
    while True:
        try:
            commands = _fetch_pending(cfg)
            consecutive_errors = 0  # reset on successful poll
            for cmd in commands:
                command_id = cmd.get("command_id", "")
                command = cmd.get("command", "")
                payload = cmd.get("payload", {})
                logger.info(f"executing {command} (id={command_id[:8]})")
                result = adapter.execute(command_id, command, payload)

                # If the result indicates a disconnection, attempt reconnection.
                if not result.ok and result.error and "not-connected" in result.error:
                    logger.warning("Resolve disconnected; attempting reconnection...")
                    if adapter.reconnect(max_attempts=3, delay=5.0):
                        logger.info("reconnected; retrying command")
                        result = adapter.execute(command_id, command, payload)
                    else:
                        logger.error("reconnection failed; command will be retried on next poll")

                _post_result(cfg, result.to_dict())
                logger.info(f"  → ok={result.ok} method={result.method} duration={result.duration_ms}ms")
        except Exception as exc:  # noqa: BLE001
            consecutive_errors += 1
            logger.error(f"controller error ({consecutive_errors}/{max_consecutive_errors}): {exc!r}")
            if consecutive_errors >= max_consecutive_errors:
                logger.error("too many consecutive errors; backing off 30s")
                time.sleep(30)
                consecutive_errors = 0
        time.sleep(cfg["poll_interval"])


if __name__ == "__main__":
    # Add the parent dir to sys.path so `from controller.adapter import ...` works
    # when run as `python -m controller.main` from the resolve_controller/ dir.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.exit(main())
