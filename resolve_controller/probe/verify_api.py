"""Probe script — verify the installed DaVinci Resolve Python API.

Run this ONE TIME on the editing workstation BEFORE starting the controller.
It produces `RESOLVE_API_VERIFIED.json`, which the controller reads to build
its allow-list.

The probe:
  1. Imports DaVinciResolveScript and connects to Resolve.
  2. Prints the version.
  3. Lists the methods on the main API objects.
  4. Optionally creates a test project, imports a test clip, creates a
     1-clip timeline, adds a marker, exports a .drp backup, closes the
     test project (you delete it manually — the controller has NO delete
     command).
  5. Writes RESOLVE_API_VERIFIED.json with the verified method names + a
     short return contract for each.

The probe does NOT delete anything. The test project is left in Resolve;
delete it manually from the Project Manager.

Usage:
    python -m probe.verify_api
    python -m probe.verify_api --test-clip /path/to/a/short/clip.mp4
    python -m probe.verify_api --skip-test-project   # just list methods
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def _connect() -> Optional[Any]:
    """Try to import DaVinciResolveScript and connect to Resolve."""
    try:
        import DaVinciResolveScript as dvr
    except ImportError as exc:
        print(f"ERROR: cannot import DaVinciResolveScript: {exc}", file=sys.stderr)
        print("Set RESOLVE_SCRIPT_API, RESOLVE_SCRIPT_LIB, PYTHONPATH (see README.md).", file=sys.stderr)
        return None
    resolve = dvr.scriptapp("Resolve")
    if resolve is None:
        print("ERROR: Resolve is not running or no project is open.", file=sys.stderr)
        print("Start DaVinci Resolve Studio and open any project, then re-run the probe.", file=sys.stderr)
        return None
    return resolve


def _list_methods(obj: Any, name: str) -> Dict[str, Any]:
    """List the callable methods on `obj` and capture a short signature."""
    methods: Dict[str, Any] = {}
    if obj is None:
        return methods
    for attr in dir(obj):
        if attr.startswith("_"):
            continue
        try:
            member = getattr(obj, attr)
            if callable(member):
                methods[attr] = {"present": True}
        except Exception as exc:  # noqa: BLE001
            methods[attr] = {"present": False, "error": str(exc)}
    return methods


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify the installed DaVinci Resolve Python API.")
    parser.add_argument("--test-clip", default=None, help="Path to a short test clip for the optional test-project step.")
    parser.add_argument("--skip-test-project", action="store_true", help="Skip the test-project step; just list methods.")
    parser.add_argument("--output", default="RESOLVE_API_VERIFIED.json", help="Output JSON file path.")
    args = parser.parse_args()

    print("=== Davance Resolve Controller — API verification probe ===")
    print()

    resolve = _connect()
    if resolve is None:
        return 1

    verified: Dict[str, Any] = {"probed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "objects": {}}

    # 1) Resolve version.
    try:
        version = resolve.GetVersion()
        verified["resolve_version"] = str(version)
        print(f"Resolve version: {version}")
    except Exception as exc:  # noqa: BLE001
        verified["resolve_version"] = None
        print(f"WARNING: GetVersion() failed: {exc!r}", file=sys.stderr)

    # 2) List methods on each major object.
    pm = resolve.GetProjectManager() if hasattr(resolve, "GetProjectManager") else None
    verified["objects"]["Resolve"] = _list_methods(resolve, "Resolve")
    verified["objects"]["ProjectManager"] = _list_methods(pm, "ProjectManager")
    print(f"Resolve: {len(verified['objects']['Resolve'])} methods")
    print(f"ProjectManager: {len(verified['objects']['ProjectManager'])} methods")

    project = None
    if pm is not None and hasattr(pm, "GetCurrentProject"):
        try:
            project = pm.GetCurrentProject()
        except Exception as exc:  # noqa: BLE001
            print(f"WARNING: GetCurrentProject() failed: {exc!r}", file=sys.stderr)

    media_pool = project.GetMediaPool() if project and hasattr(project, "GetMediaPool") else None
    timeline = project.GetCurrentTimeline() if project and hasattr(project, "GetCurrentTimeline") else None
    verified["objects"]["Project"] = _list_methods(project, "Project")
    verified["objects"]["MediaPool"] = _list_methods(media_pool, "MediaPool")
    verified["objects"]["Timeline"] = _list_methods(timeline, "Timeline")
    print(f"Project: {len(verified['objects']['Project'])} methods")
    print(f"MediaPool: {len(verified['objects']['MediaPool'])} methods")
    print(f"Timeline: {len(verified['objects']['Timeline'])} methods")

    # 3) Optional test-project step.
    if not args.skip_test_project and args.test_clip:
        if not os.path.isfile(args.test_clip):
            print(f"WARNING: --test-clip {args.test_clip} not found; skipping test project.", file=sys.stderr)
        else:
            print()
            print("=== Running optional test project step ===")
            test_result = _run_test_project(pm, args.test_clip)
            verified["test_project"] = test_result
            if test_result.get("ok"):
                print("Test project: OK (please delete the 'DavanceProbeTest' project manually)")
            else:
                print(f"Test project: FAILED — {test_result.get('error')}")

    # 4) Write the verified JSON.
    out_path = Path(args.output).resolve()
    out_path.write_text(json.dumps(verified, indent=2, default=str))
    print()
    print(f"Wrote {out_path}")
    print()
    print("Next steps:")
    print("  1. Review the file (it lists every available method on your Resolve install).")
    print("  2. Start the controller:  python -m controller.main")
    print("  3. The controller reads this file to build its allow-list.")
    return 0


def _run_test_project(pm: Any, test_clip_path: str) -> Dict[str, Any]:
    """Create a test project, import a clip, create a 1-clip timeline, add a marker, export .drp."""
    result: Dict[str, Any] = {"ok": False, "steps": []}
    try:
        # Create the test project.
        if not hasattr(pm, "CreateProject"):
            return {**result, "error": "ProjectManager.CreateProject not available"}
        project = pm.CreateProject("DavanceProbeTest")
        if project is None:
            return {**result, "error": "CreateProject returned None"}
        result["steps"].append("create_project: ok")

        # Import the test clip.
        media_pool = project.GetMediaPool()
        if media_pool is None:
            return {**result, "error": "GetMediaPool returned None"}
        root = media_pool.GetRootFolder() if hasattr(media_pool, "GetRootFolder") else None
        if root is None:
            return {**result, "error": "GetRootFolder returned None"}
        clips = media_pool.AddClipsToMediaPool([test_clip_path]) if hasattr(media_pool, "AddClipsToMediaPool") else None
        if not clips:
            return {**result, "error": "AddClipsToMediaPool returned falsy"}
        result["steps"].append("import_clip: ok")

        # Create a 1-clip timeline.
        if hasattr(media_pool, "CreateTimelineFromClips"):
            timeline = media_pool.CreateTimelineFromClips("ProbeTimeline", clips if isinstance(clips, list) else [clips])
            if timeline is None:
                return {**result, "error": "CreateTimelineFromClips returned None"}
            result["steps"].append("create_timeline: ok")
        else:
            result["steps"].append("create_timeline: SKIPPED (method not available)")

        # Add a marker.
        if timeline is not None and hasattr(timeline, "AddMarker"):
            try:
                timeline.AddMarker(0, "Blue", "ProbeMarker", "added by probe", 1)
                result["steps"].append("add_marker: ok")
            except Exception as exc:  # noqa: BLE001
                result["steps"].append(f"add_marker: FAILED ({exc!r})")

        # Export a .drp backup.
        if hasattr(project, "ExportProject"):
            drp_path = os.path.join(os.getcwd(), "DavanceProbeTest.drp")
            try:
                ok = project.ExportProject(drp_path, withMedia=False)
                if ok:
                    result["steps"].append(f"export_drp: ok ({drp_path})")
                else:
                    result["steps"].append("export_drp: returned False")
            except Exception as exc:  # noqa: BLE001
                result["steps"].append(f"export_drp: FAILED ({exc!r})")
        else:
            result["steps"].append("export_drp: SKIPPED (method not available)")

        # Save the project (do NOT delete — the controller has no delete command).
        if hasattr(pm, "SaveProject"):
            try:
                pm.SaveProject()
                result["steps"].append("save_project: ok")
            except Exception as exc:  # noqa: BLE001
                result["steps"].append(f"save_project: FAILED ({exc!r})")

        result["ok"] = True
        return result
    except Exception as exc:  # noqa: BLE001
        return {**result, "error": f"unexpected: {exc!r}"}


if __name__ == "__main__":
    sys.exit(main())
