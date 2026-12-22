"""Translate file paths between the server and this workstation.

PATH_MAP lists folder pairs, ``server folder => workstation folder``, separated
by ``;``. Example, server in Docker and projects on the Mac mini's disk:

    PATH_MAP=/app/projects => /Volumes/Studio/projects

With no PATH_MAP, paths are used as they are (server and Resolve on the same
machine). With a PATH_MAP, a path that is in none of the mapped folders is
refused instead of guessed.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Dict, List, Optional, Tuple

# Payload and result keys that hold one path, or a list of paths.
PATH_KEYS = {
    "otio_path", "output_path", "output_dir", "input_path", "source_path", "archive_folder",
    "lut_path", "cleaned_path", "backup_path", "exported", "TargetDir", "file_path", "drp_path",
    "path", "target_dir",
}
PATH_LIST_KEYS = {"files", "clip_paths", "fusion_comps"}
NESTED_LIST_KEYS = {"grades", "placements", "photos", "recipes", "photo_files"}


class PathMapError(ValueError):
    """A path is outside every mapped folder."""


def _norm(path: str) -> str:
    return path.replace("\\", "/").rstrip("/")


def parse_path_map(text: Optional[str]) -> List[Tuple[str, str]]:
    pairs: List[Tuple[str, str]] = []
    for part in (text or "").split(";"):
        if not part.strip():
            continue
        if "=>" not in part:
            raise ValueError(f"PATH_MAP entry {part.strip()!r} needs the form 'server folder => workstation folder'")
        server, local = (p.strip() for p in part.split("=>", 1))
        if not server or not local:
            raise ValueError(f"PATH_MAP entry {part.strip()!r} has an empty side")
        pairs.append((_norm(server), _norm(local)))
    # Longest prefix first, so nested folders map correctly.
    return sorted(pairs, key=lambda p: len(p[0]), reverse=True)


def _is_windows(path: str) -> bool:
    return len(path) > 1 and path[1] == ":"


def _join(base: str, rest: str) -> str:
    if not rest:
        return base
    return str(PureWindowsPath(base, rest)) if _is_windows(base) else str(PurePosixPath(base, rest))


class PathMap:
    def __init__(self, pairs: List[Tuple[str, str]]):
        self.pairs = pairs

    @classmethod
    def from_env(cls) -> "PathMap":
        return cls(parse_path_map(os.environ.get("PATH_MAP")))

    def _translate(self, path: str, to_local: bool) -> str:
        if not self.pairs or not isinstance(path, str) or not path:
            return path
        norm = _norm(path)
        for server, local in self.pairs:
            src, dst = (server, local) if to_local else (local, server)
            if norm == src or norm.startswith(src + "/"):
                return _join(dst, norm[len(src):].lstrip("/"))
        raise PathMapError(f"{path} is outside the shared folders in PATH_MAP")

    def to_local(self, path: str) -> str:
        return self._translate(path, True)

    def to_server(self, path: str) -> str:
        try:
            return self._translate(path, False)
        except PathMapError:
            return path  # results may name local-only files (e.g. a temp copy); report them as they are

    def map_payload(self, payload: Dict[str, Any], to_local: bool = True) -> Dict[str, Any]:
        convert = self.to_local if to_local else self.to_server

        def walk(value: Any, key: Optional[str] = None) -> Any:
            if isinstance(value, dict):
                return {k: walk(v, k) for k, v in value.items()}
            if key in PATH_KEYS and isinstance(value, str):
                return convert(value)
            if key in PATH_LIST_KEYS and isinstance(value, list):
                return [convert(v) if isinstance(v, str) else v for v in value]
            if key in NESTED_LIST_KEYS and isinstance(value, list):
                return [walk(v) for v in value]
            return value

        return walk(payload)


def localize_otio(otio_path: str, paths: PathMap) -> str:
    """Write a copy of the OTIO file with media paths for this workstation; return its path.

    The original is never changed. Without a PATH_MAP the original path is returned.
    """
    if not paths.pairs:
        return otio_path
    with open(otio_path, encoding="utf-8") as handle:
        data = json.load(handle)

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for key, value in node.items():
                if key == "target_url" and isinstance(value, str) and value:
                    out[key] = paths.to_local(value)
                else:
                    out[key] = walk(value)
            return out
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    local_copy = otio_path[: -len(".otio")] + ".workstation.otio" if otio_path.endswith(".otio") else otio_path + ".workstation.otio"
    with open(local_copy, "w", encoding="utf-8") as handle:
        json.dump(walk(data), handle, indent=2)
    return local_copy


def localize_comp(comp_path: str, paths: PathMap) -> str:
    """Write a copy of a Fusion composition with its Loader files on this workstation; return its path.

    The original is never changed. Without a PATH_MAP the original path is returned.
    """
    if not paths.pairs:
        return comp_path
    with open(comp_path, encoding="utf-8") as handle:
        text = handle.read()

    def swap(match: "re.Match[str]") -> str:
        server = match.group(1).replace("\\\\", "\\")
        local = paths.to_local(server).replace("\\", "\\\\")
        return f'Filename = "{local}"'

    local_copy = comp_path[: -len(".comp")] + ".workstation.comp" if comp_path.endswith(".comp") else comp_path + ".workstation.comp"
    with open(local_copy, "w", encoding="utf-8") as handle:
        handle.write(re.sub(r'Filename = "((?:[^"\\]|\\.)*)"', swap, text))
    return local_copy
