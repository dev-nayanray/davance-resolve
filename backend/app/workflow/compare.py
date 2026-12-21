"""Compare two results of the same step, field by field."""
from __future__ import annotations

import json
from typing import Any, Dict, List

MAX_CHANGES = 500
MAX_VALUE = 300


def _flatten(value: Any, path: str, out: Dict[str, Any]) -> None:
    if isinstance(value, dict) and value:
        for key in sorted(value, key=str):
            _flatten(value[key], f"{path}.{key}" if path else str(key), out)
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            _flatten(item, f"{path}[{index}]", out)
    else:
        out[path or "(result)"] = value


def _short(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and len(value) > MAX_VALUE:
        return value[:MAX_VALUE] + "…"
    return value


def compare(before: Any, after: Any) -> Dict[str, Any]:
    """Every field that was added, removed or changed between two results.

    Lists are compared position by position, so an item inserted at the top
    shows every later position as changed: what the reader sees is exact, not clever.
    """
    old: Dict[str, Any] = {}
    new: Dict[str, Any] = {}
    _flatten(before, "", old)
    _flatten(after, "", new)
    changes: List[Dict[str, Any]] = []
    for path in sorted(old.keys() | new.keys()):
        if path not in new:
            changes.append({"path": path, "change": "removed", "before": _short(old[path]), "after": None})
        elif path not in old:
            changes.append({"path": path, "change": "added", "before": None, "after": _short(new[path])})
        elif old[path] != new[path]:
            changes.append({"path": path, "change": "changed", "before": _short(old[path]), "after": _short(new[path])})
    return {
        "changes": changes[:MAX_CHANGES],
        "total_changes": len(changes),
        "unchanged": len(old.keys() & new.keys()) - sum(1 for c in changes if c["change"] == "changed"),
    }
