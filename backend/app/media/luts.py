"""The owner's LUT folder: which .cube files exist, whether each one is readable, and
which of the LUT names the color step may recommend have a file behind them.

Read-only: nothing here writes to the folder or applies a LUT.
"""
from __future__ import annotations

import math
import os
from typing import Any, Dict, List, Optional

from app.media.color import KNOWN_LUTS

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_FILES = 2000
SIZE_LIMITS = {"1D": (2, 65536), "3D": (2, 256)}


def parse_cube(path: str) -> Dict[str, Any]:
    """Read one .cube file (Adobe/Resolve format) and say whether it is usable, and if not, why."""
    entry: Dict[str, Any] = {
        "name": os.path.splitext(os.path.basename(path))[0], "file": path, "type": None, "size": None,
        "title": None, "ok": False, "problem": None,
    }
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            entry["problem"] = "file is larger than 64 MB"
            return entry
        with open(path, encoding="utf-8", errors="strict") as handle:
            lines = handle.read().splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        entry["problem"] = f"cannot read the file ({exc.__class__.__name__})"
        return entry

    lut_type: Optional[str] = None
    size = 0
    domain_min, domain_max = [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    rows = 0
    try:
        for number, raw in enumerate(lines, start=1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            word = line.split()[0].upper()
            if word == "TITLE":
                entry["title"] = line[5:].strip().strip('"') or None
            elif word in ("LUT_1D_SIZE", "LUT_3D_SIZE"):
                if lut_type is not None:
                    raise ValueError(f"line {number}: a second size line")
                lut_type = "1D" if word == "LUT_1D_SIZE" else "3D"
                size = int(line.split()[1])
            elif word == "DOMAIN_MIN":
                domain_min = [float(v) for v in line.split()[1:4]]
            elif word == "DOMAIN_MAX":
                domain_max = [float(v) for v in line.split()[1:4]]
            elif word in ("LUT_1D_INPUT_RANGE", "LUT_3D_INPUT_RANGE"):
                low, high = (float(v) for v in line.split()[1:3])
                domain_min, domain_max = [low] * 3, [high] * 3
            elif word[0].isdigit() or word[0] in "-+.":
                values = [float(v) for v in line.split()]
                if len(values) != 3 or not all(math.isfinite(v) for v in values):
                    raise ValueError(f"line {number}: expected three numbers")
                rows += 1
            else:
                raise ValueError(f"line {number}: unknown keyword {word}")
    except (ValueError, IndexError) as exc:
        entry["problem"] = str(exc) if str(exc).startswith("line") else f"not a valid .cube file ({exc})"
        return entry

    if lut_type is None:
        entry["problem"] = "no LUT_1D_SIZE or LUT_3D_SIZE line"
        return entry
    low, high = SIZE_LIMITS[lut_type]
    expected = size if lut_type == "1D" else size ** 3
    entry.update(type=lut_type, size=size)
    if not low <= size <= high:
        entry["problem"] = f"size {size} is outside {low}–{high}"
    elif len(domain_min) != 3 or len(domain_max) != 3 or any(a >= b for a, b in zip(domain_min, domain_max)):
        entry["problem"] = "DOMAIN_MIN must be below DOMAIN_MAX for every channel"
    elif rows != expected:
        entry["problem"] = f"has {rows} rows of values; a {lut_type} LUT of size {size} needs {expected}"
    else:
        entry["ok"] = True
    return entry


def scan_folder(folder: Optional[str]) -> Dict[str, Any]:
    """Every .cube file under `folder`, checked, plus the recommendable LUT names and whether each is available."""
    files: List[Dict[str, Any]] = []
    exists = bool(folder) and os.path.isdir(folder)
    truncated = False
    if exists:
        for root, dirs, names in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(names):
                if name.lower().endswith(".cube") and not name.startswith("."):
                    if len(files) >= MAX_FILES:
                        truncated = True
                        break
                    files.append(parse_cube(os.path.join(root, name)))
    by_name = {f["name"].lower(): f for f in files}
    recommended = []
    for name, info in KNOWN_LUTS.items():
        found = by_name.get(name.lower())
        if info.get("built_in"):
            state = "built into Resolve"
        elif found is None:
            state = "missing: add the file to the LUT folder"
        elif not found["ok"]:
            state = f"file is broken: {found['problem']}"
        else:
            state = "file found"
        recommended.append({
            "name": name, "type": info["type"], "purpose": info["purpose"], "built_in": bool(info.get("built_in")),
            "available": bool(info.get("built_in")) or bool(found and found["ok"]), "state": state,
            "file": found["file"] if found else None,
        })
    return {"folder": folder, "folder_exists": exists, "files": files, "truncated": truncated, "recommended": recommended}
