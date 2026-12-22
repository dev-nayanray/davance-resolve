"""Two versions of the publishing package side by side: what changed in titles, description, tags, keywords and chapters."""
from __future__ import annotations

import difflib
from typing import Any, Dict, List


def _set_diff(before: List[str], after: List[str]) -> Dict[str, List[str]]:
    low_b, low_a = {x.lower() for x in before}, {x.lower() for x in after}
    return {"added": [x for x in after if x.lower() not in low_b], "removed": [x for x in before if x.lower() not in low_a]}


def compare_packages(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    b_title = before.get("chosen_title") or (before.get("titles") or [""])[0]
    a_title = after.get("chosen_title") or (after.get("titles") or [""])[0]
    b_desc, a_desc = (before.get("description") or "").splitlines(), (after.get("description") or "").splitlines()
    diff = [line for line in difflib.unified_diff(b_desc, a_desc, lineterm="", n=0)
            if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    b_ch = [f"{c.get('timecode', '')} {c.get('title', '')}".strip() for c in before.get("chapters") or []]
    a_ch = [f"{c.get('timecode', '')} {c.get('title', '')}".strip() for c in after.get("chapters") or []]
    out = {
        "title": {"before": b_title, "after": a_title, "changed": b_title != a_title},
        "titles": _set_diff(before.get("titles") or [], after.get("titles") or []),
        "description": {"changed": b_desc != a_desc, "removed": [d[1:] for d in diff if d[0] == "-"],
                        "added": [d[1:] for d in diff if d[0] == "+"]},
        "tags": _set_diff(before.get("tags") or [], after.get("tags") or []),
        "hashtags": _set_diff(before.get("hashtags") or [], after.get("hashtags") or []),
        "keywords": _set_diff([k.get("keyword", "") for k in before.get("keywords") or []],
                              [k.get("keyword", "") for k in after.get("keywords") or []]),
        "chapters": {"before": b_ch, "after": a_ch, "changed": b_ch != a_ch},
        "changes_applied": {"before": before.get("changes_applied") or [], "after": after.get("changes_applied") or []},
    }
    out["total_changes"] = (
        int(out["title"]["changed"]) + len(out["titles"]["added"]) + len(out["titles"]["removed"])
        + len(out["description"]["added"]) + len(out["description"]["removed"])
        + sum(len(out[k]["added"]) + len(out[k]["removed"]) for k in ("tags", "hashtags", "keywords"))
        + int(out["chapters"]["changed"])
    )
    return out
