"""The source-of-truth validator.

Every agent output is validated against its Pydantic schema. Beyond schema
validation, this module enforces the "never invent metadata / license
evidence / QC values / search volumes" rule:

  - For HARD_MEASURED_FIELDS (duration, width, height, loudness, sha256,
    scene_cuts, ...), a SourcedValue must come from a deterministic tool
    (ffprobe, ffmpeg, pyscenedetect, phash, pyloudnorm, whisper, sha256).
    `source = unknown` or `human_input` on these fields is REJECTED.

  - For non-measured fields (creative judgment, descriptions, suggestions),
    `source = unknown` is allowed (the LLM is allowed to be creative).

This validator is called by the agent framework after the LLM returns;
a validation failure moves the task to FAILED with the schema errors
recorded (no retry — the output is wrong, retrying is wasteful).
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.agents.schemas import HARD_MEASURED_FIELDS, VALID_SOURCES, SourcedValue

# Sources that are acceptable for HARD_MEASURED_FIELDS (deterministic tools only).
DETERMINISTIC_SOURCES = {
    "ffprobe", "ffmpeg", "pyscenedetect", "phash", "pyloudnorm", "whisper", "sha256",
    # Phase 4: librosa for audio feature extraction (RMS, spectral centroid, onsets).
    "librosa",
}


def _walk(obj: Any, path: str, problems: List[str]) -> None:
    """Recursively walk an agent output dict, checking SourcedValue fields."""
    if isinstance(obj, dict):
        # Is this dict a SourcedValue? (has 'value' and 'source' keys)
        if "value" in obj and "source" in obj and len(obj) <= 3:
            _check_sourced_value(obj, path, problems)
        else:
            for key, val in obj.items():
                _walk(val, f"{path}.{key}", problems)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _walk(item, f"{path}[{i}]", problems)


def _check_sourced_value(sv: Dict[str, Any], path: str, problems: List[str]) -> None:
    source = sv.get("source", "")
    if source not in VALID_SOURCES:
        problems.append(f"{path}.source = {source!r} (not in {sorted(VALID_SOURCES)})")
        return
    # If the field name (last segment of path) is a HARD_MEASURED_FIELD,
    # the source must be a deterministic tool.
    field_name = path.rsplit(".", 1)[-1].split("[")[0]
    if field_name in HARD_MEASURED_FIELDS and source not in DETERMINISTIC_SOURCES:
        problems.append(
            f"{path}: field {field_name!r} requires a deterministic source "
            f"({sorted(DETERMINISTIC_SOURCES)}), got {source!r}"
        )


def validate_output(output_dict: Dict[str, Any], agent_id: str) -> Tuple[bool, List[str]]:
    """Validate an agent output dict against the source-of-truth rules.

    Returns (ok, problems). Pydantic schema validation is done separately
    by the agent framework (in `BaseAgent.run`); this function does the
    provenance walk on the already-parsed dict.
    """
    problems: List[str] = []
    _walk(output_dict, agent_id, problems)
    return (len(problems) == 0, problems)
