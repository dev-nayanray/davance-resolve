"""Freshness-based process health markers for worker/reaper services.

The marker is a small JSON document replaced atomically. Docker health
checks call this module and fail when the marker is missing, malformed,
stopped, owned by another process identity, or older than the configured
staleness threshold. Mere file existence is never treated as healthy.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional


def write_health_marker(
    path: str | Path,
    *,
    service: str,
    worker_id: str,
    state: str,
    current_task_id: Optional[str] = None,
    timestamp: Optional[float] = None,
) -> None:
    """Atomically replace a health marker."""
    marker_path = Path(path)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, Any] = {
        "service": service,
        "worker_id": worker_id,
        "pid": os.getpid(),
        "state": state,
        "current_task_id": current_task_id,
        "timestamp": time.time() if timestamp is None else timestamp,
    }
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{marker_path.name}.", suffix=".tmp", dir=str(marker_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, marker_path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def read_health_marker(path: str | Path) -> Optional[Dict[str, Any]]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def health_marker_is_fresh(
    path: str | Path,
    *,
    stale_seconds: float,
    service: Optional[str] = None,
    now: Optional[float] = None,
) -> bool:
    payload = read_health_marker(path)
    if not payload:
        return False
    if service is not None and payload.get("service") != service:
        return False
    if payload.get("state") in {"stopped", "stopping", "failed"}:
        return False
    try:
        timestamp = float(payload["timestamp"])
        pid = int(payload["pid"])
    except (KeyError, TypeError, ValueError):
        return False
    if pid <= 0 or not payload.get("worker_id"):
        return False
    age = (time.time() if now is None else now) - timestamp
    # A small future skew is tolerated; a marker from the distant future is
    # not evidence of a currently running process.
    return -5.0 <= age <= stale_seconds


def remove_health_marker(path: str | Path) -> None:
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a DAVANCE process health marker")
    parser.add_argument("--check", required=True, help="Health marker path")
    parser.add_argument("--service", default=None)
    parser.add_argument("--stale-seconds", type=float, required=True)
    args = parser.parse_args(argv)
    healthy = health_marker_is_fresh(
        args.check, stale_seconds=args.stale_seconds, service=args.service
    )
    print("healthy" if healthy else "unhealthy")
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
