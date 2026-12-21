"""Resolve Controller main — polls backend and executes one command at a time.

Run from resolve_controller/:  python -m controller.main
Configuration is read from environment variables, with .env as a fallback.
"""

from __future__ import annotations

import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from loguru import logger

from controller.adapter import ALLOWED_COMMANDS, READ_ONLY_COMMANDS  # one allow-list for the controller


def _load_dotenv() -> None:
    """Load simple KEY=VALUE pairs from .env without overriding the shell."""
    candidates = [Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env"]
    for path in candidates:
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)
        break


def _config() -> Dict[str, Any]:
    _load_dotenv()
    project_root = os.environ.get("PROJECT_ROOT", "")
    return {
        "backend_url": os.environ.get("BACKEND_URL", "http://localhost:8000").rstrip("/"),
        "service_token": os.environ.get("CONTROLLER_SERVICE_TOKEN", ""),
        "controller_id": os.environ.get(
            "CONTROLLER_ID", f"resolve-controller-{socket.gethostname()}-{os.getpid()}"
        ),
        "poll_interval": float(os.environ.get("POLL_INTERVAL_SECONDS", "2")),
        "heartbeat_interval": float(os.environ.get("HEARTBEAT_INTERVAL_SECONDS", "30")),
        "project_root": project_root,
        "verified_path": os.environ.get("RESOLVE_API_VERIFIED_PATH", "RESOLVE_API_VERIFIED.json"),
        "archive_folder": os.environ.get(
            "ARCHIVE_FOLDER", os.path.join(project_root or ".", "14_Archive")
        ),
    }


def _headers(cfg: Dict[str, Any]) -> Dict[str, str]:
    return {
        "X-Service-Token": cfg["service_token"],
        "X-Controller-ID": cfg["controller_id"],
        "Content-Type": "application/json",
    }


def _fetch_pending(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    resp = requests.get(
        f"{cfg['backend_url']}/controller/pending_commands",
        headers=_headers(cfg),
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json().get("commands", [])


def _heartbeat(cfg: Dict[str, Any], status: Optional[Dict[str, Any]] = None) -> bool:
    """Tell the server this controller is alive and what the probe verified on this workstation."""
    try:
        resp = requests.post(
            f"{cfg['backend_url']}/controller/heartbeat",
            headers=_headers(cfg),
            json={"status": status or {}},
            timeout=10,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"controller heartbeat failed: {exc!r}")
        return False


def _post_result_once(cfg: Dict[str, Any], result_dict: Dict[str, Any]) -> bool:
    try:
        resp = requests.post(
            f"{cfg['backend_url']}/controller/result",
            headers=_headers(cfg),
            json=result_dict,
            timeout=10,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"post result failed: {exc!r}")
        return False


def _post_result_with_retry(
    cfg: Dict[str, Any],
    result_dict: Dict[str, Any],
    stop_event: threading.Event,
    *,
    attempts: int = 5,
) -> bool:
    """Retry the exact result; backend duplicate submission is idempotent."""
    delay = 1.0
    for attempt in range(1, attempts + 1):
        if _post_result_once(cfg, result_dict):
            return True
        if attempt < attempts:
            stop_event.wait(delay)
            delay = min(delay * 2, 30.0)
    return False


def main() -> int:
    cfg = _config()
    if not cfg["service_token"]:
        logger.error("CONTROLLER_SERVICE_TOKEN not set; copy .env.example to .env and edit it")
        return 1
    if cfg["backend_url"].startswith("http://") and "localhost" not in cfg["backend_url"] and "127.0.0.1" not in cfg["backend_url"]:
        logger.warning("BACKEND_URL is not HTTPS; use HTTPS outside local development")

    stop = threading.Event()

    def _handle_signal(signum, _frame):  # noqa: ANN001
        logger.info(f"controller received signal {signum}; finishing current command then stopping")
        stop.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    logger.info(f"Resolve Controller {cfg['controller_id']} starting (backend={cfg['backend_url']})")
    logger.info(f"verified path: {cfg['verified_path']}")
    logger.info(f"archive folder: {cfg['archive_folder']}")

    from controller.adapter import ResolveAdapter
    from controller.paths import PathMap

    try:
        path_map = PathMap.from_env()
    except ValueError as exc:
        logger.error(f"PATH_MAP is not valid: {exc}")
        return 1
    if path_map.pairs:
        logger.info(f"path map: {len(path_map.pairs)} shared folder(s)")
    adapter = ResolveAdapter(
        verified_json_path=cfg["verified_path"],
        archive_folder=cfg["archive_folder"],
        path_map=path_map,
    )
    if not adapter.is_verified:
        logger.error(
            "Resolve API NOT verified. Run the workstation acceptance probe first:\n"
            "    python -m probe.verify_api --test-clip /path/to/clip.mov\n"
            "The controller remains fail-closed until a passing report exists."
        )
    elif not adapter.connect():
        # Stay up: the heartbeat tells the dashboard why nothing runs, and each command tries again.
        logger.error("cannot use Resolve yet; commands will be refused until it is reachable")
    else:
        logger.info(f"connected to Resolve {adapter.resolve_version}")

    pending_result: Optional[Dict[str, Any]] = None
    consecutive_errors = 0
    last_heartbeat = 0.0
    while not stop.is_set():
        try:
            if time.monotonic() - last_heartbeat >= cfg["heartbeat_interval"]:
                _heartbeat(cfg, adapter.status_summary())
                last_heartbeat = time.monotonic()

            # Never execute another command while a previous result is
            # unacknowledged. Re-posting the exact result is idempotent.
            if pending_result is not None:
                if _post_result_with_retry(cfg, pending_result, stop):
                    pending_result = None
                else:
                    stop.wait(cfg["poll_interval"])
                    continue

            commands = _fetch_pending(cfg)
            consecutive_errors = 0
            for cmd in commands[:1]:  # backend claims at most one; enforce locally too
                command_id = cmd.get("command_id", "")
                command = cmd.get("command", "")
                payload = cmd.get("payload", {}) or {}
                claim_token = cmd.get("claim_token", "")
                logger.info(f"executing {command} (id={command_id[:8]})")
                if command not in ALLOWED_COMMANDS:
                    result_dict = {
                        "command_id": command_id,
                        "ok": False,
                        "value": None,
                        "error": f"command {command!r} not in allow-list",
                        "method": command,
                        "resolve_version": adapter.resolve_version,
                        "duration_ms": 0,
                    }
                else:
                    result = adapter.execute(command_id, command, payload)
                    # Only read-only commands may be retried after reconnect.
                    # A mutating command with a lost connection may already
                    # have executed; report failure for reconciliation.
                    if (
                        not result.ok
                        and result.error
                        and "not-connected" in result.error
                        and command in READ_ONLY_COMMANDS
                    ):
                        logger.warning("Resolve disconnected; reconnecting for read-only retry")
                        if adapter.reconnect(max_attempts=3, delay=2.0):
                            result = adapter.execute(command_id, command, payload)
                    result_dict = result.to_dict()
                result_dict["claim_token"] = claim_token
                result_dict["controller_id"] = cfg["controller_id"]
                if _post_result_with_retry(cfg, result_dict, stop):
                    logger.info(f"  → ok={result_dict['ok']} method={result_dict.get('method')}")
                else:
                    pending_result = result_dict
                    logger.error("result acknowledgement failed; will re-post exact result before new work")
        except Exception as exc:  # noqa: BLE001
            consecutive_errors += 1
            logger.error(f"controller error ({consecutive_errors}): {exc!r}")
            stop.wait(min(30.0, cfg["poll_interval"] * (2 ** min(consecutive_errors, 4))))
            continue
        stop.wait(cfg["poll_interval"])
    logger.info("Resolve Controller stopped")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.exit(main())
