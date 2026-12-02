"""Real A03 Editing & Storytelling agent.

Phase 3 implementation. Reads A02's verified footage analysis and produces
an editing blueprint with per-shot ID + timecode provenance — every shot
references a real source file (sha256) and timecode within that file's
duration. The source-of-truth validator enforces this.

Phase 3 uses a deterministic heuristic (no LLM call): it builds a simple
opening → main → closing structure from the first 3 unique clips. Phase 4+
can swap in an LLM for the creative blueprint (hook, B-roll selection,
pacing) while keeping the provenance constraints enforced by the schema.

Hard rule (enforced by the schema validator):
  Every shot's `source_file_id` must reference a real sha256 from the A02
  media_inventory. The `in_point_seconds` and `out_point_seconds` must be
  within that file's duration_seconds.
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A03Output


class A03Real(BaseAgent):
    AGENT_ID = "A03"
    OUTPUT_MODEL = A03Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A03 editing blueprint from A02's verified footage analysis.

        `input_data["media_inventory"]` is the A02 output's `media_inventory` list.
        """
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        # Filter to unique (non-duplicate) video files with a non-zero duration.
        usable = [
            m
            for m in media
            if m.get("duplicate_of") is None
            and (m.get("duration_seconds") or {}).get("value", 0) > 0
            and (m.get("width") or {}).get("value", 0) > 0
        ]
        # Sort by duration descending (longest clips first — better source material).
        usable.sort(key=lambda m: (m.get("duration_seconds") or {}).get("value", 0), reverse=True)

        shots: List[Dict[str, Any]] = []
        # Phase 3 heuristic: take the first 3 usable clips and assign roles.
        # Each clip contributes one shot of up to 15 seconds.
        roles = ["A-roll", "B-roll", "cutaway"]
        for i, m in enumerate(usable[:3]):
            duration = (m.get("duration_seconds") or {}).get("value", 0)
            in_point = min(1.0, max(0.0, duration - 1.0)) if duration > 0 else 0.0
            out_point = min(in_point + 15.0, duration) if duration > 0 else in_point
            shots.append(
                {
                    "shot_id": f"shot_{i+1:03d}",
                    "source_file_id": m.get("sha256", ""),
                    "in_point_seconds": round(in_point, 3),
                    "out_point_seconds": round(out_point, 3),
                    "role": roles[i % len(roles)],
                }
            )

        # If no usable footage, produce an empty (but valid) blueprint.
        if not shots:
            return {
                "agent_id": "A03",
                "schema_version": "0.1.0",
                "summary": "No usable footage found (no unique video files with non-zero duration).",
                "warnings": ["no usable footage — provide raw video files in 02_Raw_Footage"],
                "editing_blueprint": {"structure": "empty", "reason": "no usable footage"},
                "shots": [],
                "timeline_structure": {"tracks": [], "clip_count": 0},
                "scene_timing": {},
            }

        # Blueprint: hook (first 5s) → main (middle 80%) → closing (last 15%).
        total_duration = sum(s["out_point_seconds"] - s["in_point_seconds"] for s in shots)
        hook_end = min(5.0, total_duration * 0.2)
        closing_start = max(hook_end, total_duration * 0.85)
        return {
            "agent_id": "A03",
            "schema_version": "0.1.0",
            "summary": f"Editing blueprint produced from {len(shots)} shot(s). Total: {total_duration:.1f}s.",
            "warnings": [] if len(shots) >= 3 else [f"only {len(shots)} usable shot(s); recommend at least 3 clips"],
            "editing_blueprint": {
                "structure": "hook → main → closing",
                "hook_end_seconds": round(hook_end, 3),
                "closing_start_seconds": round(closing_start, 3),
                "target_duration": round(total_duration, 3),
            },
            "shots": shots,
            "timeline_structure": {
                "tracks": ["V1", "A1"],
                "clip_count": len(shots),
                "total_duration_seconds": round(total_duration, 3),
            },
            "scene_timing": {
                "opening": round(hook_end, 3),
                "main": round(closing_start - hook_end, 3),
                "closing": round(total_duration - closing_start, 3),
            },
        }
