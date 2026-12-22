"""Compare two edit versions, and two grades: what was added, removed, trimmed or moved, and what changed role.

The edits are compared per clip (a clip can be used more than once, so its uses are summed), the grades per clip
and node. Every number comes from the two stored versions; nothing is estimated.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

TRIM_TOLERANCE = 0.05  # seconds: frame rounding is not a trim


def _uses(edit: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    uses: Dict[str, Dict[str, Any]] = {}
    tracks = (edit.get("main") or {}).get("tracks") or {}
    for track in ("V1", "V2"):
        for event in tracks.get(track) or []:
            use = uses.setdefault(event["source_file_id"], {"file": event.get("file"), "seconds": 0.0, "uses": 0,
                                                           "sections": [], "tracks": []})
            use["seconds"] = round(use["seconds"] + float(event.get("seconds") or 0.0), 3)
            use["uses"] += 1
            if event.get("section") not in use["sections"]:
                use["sections"].append(event.get("section"))
            if track not in use["tracks"]:
                use["tracks"].append(track)
    return uses


def compare_edits(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    """a is the older version, b the newer."""
    ua, ub = _uses(a), _uses(b)
    added = [{"source_file_id": s, **ub[s]} for s in ub if s not in ua]
    removed = [{"source_file_id": s, **ua[s]} for s in ua if s not in ub]
    trimmed, moved = [], []
    for sha in ua.keys() & ub.keys():
        before, after = ua[sha], ub[sha]
        if abs(before["seconds"] - after["seconds"]) > TRIM_TOLERANCE or before["uses"] != after["uses"]:
            trimmed.append({"source_file_id": sha, "file": after["file"], "seconds_before": before["seconds"],
                            "seconds_after": after["seconds"], "uses_before": before["uses"], "uses_after": after["uses"]})
        if sorted(before["sections"], key=str) != sorted(after["sections"], key=str) or before["tracks"] != after["tracks"]:
            moved.append({"source_file_id": sha, "file": after["file"], "sections_before": before["sections"],
                          "sections_after": after["sections"], "tracks_before": before["tracks"],
                          "tracks_after": after["tracks"]})
    roles_a = {c["source_file_id"]: c for c in a.get("clips") or []}
    role_changes = [
        {"source_file_id": c["source_file_id"], "file": c.get("file"), "before": roles_a[c["source_file_id"]].get("role"),
         "after": c.get("role"), "because": c.get("role_source")}
        for c in b.get("clips") or []
        if c["source_file_id"] in roles_a and roles_a[c["source_file_id"]].get("role") != c.get("role")
    ]
    sections_a = {s["id"]: s for s in a.get("sections") or []}
    sections = [
        {"id": s["id"], "title": s.get("title"), "seconds_before": (sections_a.get(s["id"]) or {}).get("seconds"),
         "seconds_after": s.get("seconds")}
        for s in b.get("sections") or []
    ]
    totals = {kind: {"before": (a.get(kind) or {}).get("seconds"), "after": (b.get(kind) or {}).get("seconds")}
              for kind in ("main", "highlight", "short")}
    by_name = lambda rows: sorted(rows, key=lambda r: str(r.get("file")))  # noqa: E731
    return {
        "added": by_name(added),
        "removed": by_name(removed),
        "trimmed": by_name(trimmed),
        "moved": by_name(moved),
        "role_changes": by_name(role_changes),
        "sections": sections,
        "totals": totals,
        "changes_before": a.get("overrides_applied") or [],
        "changes_after": b.get("overrides_applied") or [],
        "same": not (added or removed or trimmed or moved or role_changes),
    }


def _grade_rows(color: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    rows: Dict[str, Dict[str, Any]] = {}
    for clip in (color or {}).get("clips") or []:
        rows[clip.get("source_file_id") or clip.get("file")] = clip
    return rows


def compare_grades(a: Optional[Dict[str, Any]], b: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """a and b are color outputs' color_plan; each lists clips with their nodes."""
    ga, gb = _grade_rows(a), _grade_rows(b)
    changed = []
    for key in sorted(ga.keys() | gb.keys(), key=str):
        before, after = ga.get(key) or {}, gb.get(key) or {}
        if before.get("nodes") != after.get("nodes"):
            changed.append({"source_file_id": key, "file": after.get("file") or before.get("file"),
                            "nodes_before": before.get("nodes"), "nodes_after": after.get("nodes")})
    return {"look_before": (a or {}).get("look"), "look_after": (b or {}).get("look"), "changed": changed,
            "same": not changed and (a or {}).get("look") == (b or {}).get("look")}
