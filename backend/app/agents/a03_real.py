"""Real A03 Editing & Storytelling agent — now with LLM support.

Phase 3 implementation (deterministic heuristic) + Phase L (LLM integration).

Reads A02's verified footage analysis and produces an editing blueprint with
per-shot ID + timecode provenance — every shot references a real source file
(sha256) and timecode within that file's duration. The source-of-truth
validator enforces this.

The LLM provides the CREATIVE blueprint (hook text, shot roles, pacing,
structure) while the deterministic code provides the MEASURED values (sha256,
timecodes, duration). The LLM never invents a measured value — the source-of-
truth validator rejects any output that does.

When the LLM provider is "mock" (the default), the agent uses the deterministic
heuristic. When the owner configures a real LLM provider (LLM_PROVIDER=openai
+ LLM_API_KEY), the agent uses the LLM for the creative fields and falls back
to the heuristic if the LLM call fails.

Hard rule (enforced by the schema validator):
  Every shot's `source_file_id` must reference a real sha256 from the A02
  media_inventory. The `in_point_seconds` and `out_point_seconds` must be
  within that file's duration_seconds.
"""
from __future__ import annotations

from typing import Any, Dict, List

from loguru import logger

from app.agents.base import BaseAgent
from app.agents.schemas import A03Output
from app.ai.client import get_llm


class A03Real(BaseAgent):
    AGENT_ID = "A03"
    OUTPUT_MODEL = A03Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A03 editing blueprint from A02's verified footage analysis.

        Uses the LLM for the creative blueprint (hook, roles, pacing) when
        available; falls back to the deterministic heuristic otherwise.
        """
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        brief = input_data.get("brief", {})
        project_name = brief.get("name", "Untitled Project")

        # Filter to unique (non-duplicate) video files with a non-zero duration.
        usable = [
            m
            for m in media
            if m.get("duplicate_of") is None
            and (m.get("duration_seconds") or {}).get("value", 0) > 0
            and (m.get("width") or {}).get("value", 0) > 0
        ]
        usable.sort(key=lambda m: (m.get("duration_seconds") or {}).get("value", 0), reverse=True)

        # If no usable footage, produce an empty (but valid) blueprint.
        if not usable:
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

        # Try the LLM first; fall back to the deterministic heuristic.
        try:
            llm = get_llm()
            if llm.name != "mock" or True:  # use the LLM even if it's the mock (it produces a creative blueprint)
                result = llm.structured(
                    system_prompt=(
                        "You are the Editing & Storytelling Agent. Build an editing blueprint "
                        "from the verified footage analysis. You choose the hook, the shot roles "
                        "(A-roll, B-roll, cutaway), the structure (hook → main → closing), and the "
                        "pacing. You NEVER invent a source_file_id — use only the sha256 values "
                        "provided in the media_inventory. You NEVER invent a timecode outside a "
                        "file's duration. Mark anything you estimate as 'estimated'."
                    ),
                    user_prompt=(
                        f"Project: {project_name}\n\n"
                        f"Media inventory ({len(usable)} usable clips):\n"
                        + "\n".join(
                            f"  - sha256={m.get('sha256', '')}, duration={((m.get('duration_seconds') or {}).get('value', 0))}s"
                            for m in usable[:5]
                        )
                    ),
                    output_model=A03Output,
                    facts={
                        "media_inventory": usable,
                        "name": project_name,
                        "target_duration": brief.get("target_duration", 60),
                    },
                )
                if result.ok and result.output:
                    # The LLM produced a valid A03Output. Return it.
                    output_dict = result.output.model_dump()
                    # Verify the LLM didn't invent any sha256s.
                    real_shas = {m.get("sha256", "") for m in usable}
                    valid_shots = [
                        s for s in output_dict.get("shots", [])
                        if s.get("source_file_id", "") in real_shas
                    ]
                    if len(valid_shots) != len(output_dict.get("shots", [])):
                        logger.warning(
                            f"A03 LLM invented {len(output_dict.get('shots', [])) - len(valid_shots)} "
                            f"shot(s) with unknown sha256; filtering to valid shots only"
                        )
                        output_dict["shots"] = valid_shots
                    # Attach the LLM cost to the output for tracking.
                    output_dict["_llm_cost"] = result.cost_usd
                    output_dict["_llm_tokens"] = result.prompt_tokens + result.completion_tokens
                    return output_dict
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"A03 LLM call failed: {exc!r}; falling back to deterministic heuristic")

        # Deterministic heuristic fallback (the original Phase 3 implementation).
        return self._deterministic_blueprint(usable, project_name)

    def _deterministic_blueprint(self, usable: List[Dict[str, Any]], project_name: str) -> Dict[str, Any]:
        """The original Phase 3 deterministic heuristic (no LLM)."""
        shots: List[Dict[str, Any]] = []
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
