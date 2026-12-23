"""Phase 11: run the whole studio against a running backend, as the owner, over HTTP.

Creates a documentary (generated clips) and a photo project (generated photos), adds their files and licences, and then
acts as the owner while the real worker does the work: starts held steps and APPROVES EVERY GATE, including the final
render, publishing and the final photo approval. Use it only on a test installation with a throwaway database, never
on your real projects.

    python -m scripts.run_integration --url http://127.0.0.1:8010 --email owner@example.com --password ... \
        --root /tmp/davance-phase11 --mode HYBRID --i-understand-this-approves-everything

Prints one JSON report; exit code 0 when both projects finished with every step done.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _media(root: Path, kind: str) -> int:
    if kind == "video":
        from app.tests._fixtures import ensure_fixtures

        raw = root / "02_Raw_Footage"
        raw.mkdir(parents=True, exist_ok=True)
        for source, name in zip(ensure_fixtures(), ("interview_ranger.mp4", "forest_morning.mp4", "river_birds.mp4")):
            shutil.copy(source, raw / name)
        return 3
    import numpy as np

    from app.tests.test_phase10 import _portrait, _scene, _write

    images = root / "04_Images"
    images.mkdir(parents=True, exist_ok=True)
    _write(images / "a_landscape.jpg", _scene(21))
    _write(images / "b_warm.jpg", _scene(22) * np.array([1.0, 0.95, 0.72], np.float32))
    _write(images / "c_portrait.jpg", _portrait(23))
    _write(images / "d_dark.jpg", _scene(24) * 0.35)
    return 4


class Owner:
    def __init__(self, url: str, email: str, password: str):
        self.http = httpx.Client(base_url=url, timeout=60)
        token = self.http.post("/auth/login", json={"email": email, "password": password})
        token.raise_for_status()
        self.http.headers["Authorization"] = f"Bearer {token.json()['access_token']}"

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.http.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {response.status_code} {response.text[:300]}")
        return response.json() if response.content else None

    def create(self, kind: str, name: str, root: Path, mode: str) -> Dict[str, Any]:
        expected = _media(root, kind)
        body: Dict[str, Any] = {"name": name, "operating_mode": mode, "brief": {"topic": "the forests and rivers near Sendai"}}
        if kind == "video":
            body.update(type="documentary", target_platforms={"youtube": True, "facebook": True, "instagram": True},
                        target_duration=12, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360")
        else:
            body.update(type="photo")
        project = self.call("POST", "/projects", json=body)
        intake = self.call("POST", f"/projects/{project['id']}/media_intake", json={"project_root": str(root)})
        if intake["assets_created"] != expected:
            raise RuntimeError(f"{name}: {intake['assets_created']} files taken in, {expected} expected")
        evidence = root / "12_License_Evidence" / "own_material.txt"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text("Licence evidence: generated test material")
        for asset in self.call("GET", f"/projects/{project['id']}/assets"):
            self.call("PATCH", f"/projects/{project['id']}/assets/{asset['id']}",
                      json={"license_type": "owner-owned", "evidence_pointer": str(evidence), "commercial_use": True})
        return {"id": project["id"], "name": name, "kind": kind, "decided": [], "started": [], "done": False}

    def move(self, project: Dict[str, Any]) -> str:
        """One owner move for this project: 'done', 'moved', 'waiting' (the worker is busy) or 'failed: ...'."""
        detail = self.call("GET", f"/projects/{project['id']}")
        if detail["status"] == "COMPLETED":
            return "done"
        failed = [t for t in detail["tasks"] if t["status"] in ("FAILED", "BLOCKED", "NEEDS_REVIEW")]
        if failed:
            return "failed: " + "; ".join(f"{t['stage_name']} {t['status']}: {t['error'] or t['hold_reason']}" for t in failed)
        pending = self.call("GET", "/approvals/pending", params={"project_id": project["id"]})
        if pending:
            item = pending[0]
            body = {k: item[k] for k in ("project_id", "approval_type", "artifact_ref", "artifact_version")}
            self.call("POST", "/approvals", json={**body, "decision": "APPROVE", "comments": "Phase 11 test run"})
            project["decided"].append(item["stage_name"])
            return "moved"
        startable = [t for t in detail["tasks"] if t["can_start"]]
        if startable:
            self.call("POST", f"/tasks/{startable[0]['id']}/start")
            project["started"].append(startable[0]["stage_name"])
            return "moved"
        return "waiting"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--root", required=True, help="an empty folder for the generated test projects")
    parser.add_argument("--mode", default="HYBRID", choices=["AUTO", "MANUAL", "HYBRID", "CUSTOM"])
    parser.add_argument("--name", default="Phase 11", help="prefix of the test projects' names")
    parser.add_argument("--timeout", type=float, default=1800.0, help="seconds")
    parser.add_argument("--i-understand-this-approves-everything", dest="confirmed", action="store_true")
    args = parser.parse_args()
    if not args.confirmed:
        parser.error("this approves every gate of the test projects; pass --i-understand-this-approves-everything")
    root = Path(args.root)
    if root.exists() and any(root.iterdir()):
        parser.error(f"{root} is not empty")
    owner = Owner(args.url, args.email, args.password)
    started = time.monotonic()
    projects: List[Dict[str, Any]] = [
        owner.create("video", f"{args.name} Documentary", root / "documentary", args.mode),
        owner.create("photo", f"{args.name} Photos", root / "photos", args.mode),
    ]
    problems: List[str] = []
    while not all(p["done"] for p in projects) and not problems:
        if time.monotonic() - started > args.timeout:
            problems.append(f"not finished after {args.timeout:.0f} s")
            break
        moved = False
        for project in (p for p in projects if not p["done"]):
            outcome = owner.move(project)
            if outcome == "done":
                project["done"], project["seconds"] = True, round(time.monotonic() - started, 1)
            elif outcome.startswith("failed"):
                problems.append(f"{project['name']}: {outcome}")
            moved = moved or outcome == "moved"
        if not moved:
            time.sleep(1.0)
    report = {"mode": args.mode, "seconds": round(time.monotonic() - started, 1), "problems": problems, "projects": []}
    for project in projects:
        detail = owner.call("GET", f"/projects/{project['id']}")
        report["projects"].append({
            "name": project["name"], "id": project["id"], "status": detail["status"], "seconds": project.get("seconds"),
            "steps": len(detail["tasks"]),
            "steps_done": sum(t["status"] in ("SUCCEEDED", "APPROVED") for t in detail["tasks"]),
            "owner_decisions": project["decided"], "owner_starts": project["started"],
        })
    print(json.dumps(report, indent=2))
    return 0 if not problems and all(p["status"] == "COMPLETED" for p in report["projects"]) else 1


if __name__ == "__main__":
    sys.exit(main())
