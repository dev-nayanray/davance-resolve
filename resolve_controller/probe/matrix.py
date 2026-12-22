"""Turn a probe report into the capability matrix (Markdown).

    python -m probe.matrix RESOLVE_ACCEPTANCE_REPORT.json > RESOLVE_CAPABILITY_MATRIX.md
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

CHECK_LABELS = {
    "python_compatibility": "Python version Resolve can load",
    "resolve_import": "DaVinciResolveScript module imports",
    "resolve_connection": "Connects to the running Resolve",
    "resolve_version": "Resolve 20 or later",
    "resolve_studio": "Studio edition (needed for external scripting)",
    "disposable_project": "Creates a throwaway test project",
    "project_settings": "Sets the timeline frame rate and size",
    "media_import": "Imports media (MediaPool.ImportMedia)",
    "otio_timeline_import": "Imports the edit as OTIO (MediaPool.ImportTimelineFromFile)",
    "marker": "Adds and reads back a timeline marker",
    "project_save": "Saves the project",
    "drp_backup": "Writes a .drp backup (ProjectManager.ExportProject)",
    "render_queue": "Queues, renders and finishes a job",
    "render_cancel": "Stops a running render",
}
FEATURE_LABELS = {
    "cdl": ("Colour plan applied as CDL (TimelineItem.SetCDL)", "set the wheels by hand"),
    "lut": ("Camera conversion LUT on node 1 (TimelineItem.SetLUT)", "pick the LUT by hand"),
    "fusion_title": ("Title card with the project name (Text+)", "add the title by hand"),
    "audio_placement": ("Cleaned audio placed under the picture", "place the WAVs by hand"),
    "photo": ("Photo page: album, colour version, preview and export (Resolve 21.2 Photo API)",
              "edit and export the photos on the Photo page by hand"),
}


def render_matrix(report: Dict[str, Any]) -> str:
    resolve = report.get("resolve") or {}
    lines: List[str] = [
        "# Resolve capability matrix",
        "",
        f"Probe result: **{report.get('status', 'NOT RUN')}**  ",
        f"Run at: {report.get('generated_at', 'never')}  ",
        f"Resolve: {resolve.get('version') or 'unknown'} ({resolve.get('edition') or 'unknown edition'})  ",
        f"Platform: {(report.get('workstation') or {}).get('platform', 'unknown')}",
        "",
    ]
    if "STAND-IN" in str(resolve.get("edition") or ""):
        lines += ["> **This run used the test stand-in, not DaVinci Resolve.** It shows the probe and controller "
                  "work; it says nothing about a real Resolve.", ""]
    lines += ["## Required (the controller runs nothing unless all pass)", "", "| Check | Result | Detail |",
              "|---|---|---|"]
    checks = {c.get("name"): c for c in report.get("checks") or [] if isinstance(c, dict)}
    for name, label in CHECK_LABELS.items():
        check = checks.get(name) or {}
        lines.append(f"| {label} | {check.get('status', 'NOT RUN')} | {_cell(check.get('detail'))} |")
    lines += ["", "## Optional features (a feature that did not pass becomes a manual step)", "",
              "| Feature | Result | If it did not pass | Detail |", "|---|---|---|---|"]
    features = report.get("features") or {}
    for name, (label, manual) in FEATURE_LABELS.items():
        feature = features.get(name) or {}
        status = feature.get("status", "NOT_TESTED")
        lines.append(f"| {label} | {status} | {'-' if status == 'PASS' else manual} | {_cell(feature.get('detail'))} |")
    errors = report.get("validation_errors") or []
    if errors:
        lines += ["", "## Why the probe did not pass", ""] + [f"- {e}" for e in errors]
    return "\n".join(lines) + "\n"


def _cell(text: Any) -> str:
    return str(text or "").replace("|", "/").replace("\n", " ")[:200]


def main(argv: List[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    print(render_matrix(json.loads(Path(argv[0]).read_text(encoding="utf-8"))), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
