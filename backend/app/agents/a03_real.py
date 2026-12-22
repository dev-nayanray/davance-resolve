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

import os
from typing import Any, Dict, List

from loguru import logger

from app.agents.base import BaseAgent
from app.agents.schemas import A03Output
from app.ai.client import get_llm


class A03Real(BaseAgent):
    AGENT_ID = "A03"
    USES_AI = True
    OUTPUT_MODEL = A03Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A03 editing blueprint from A02's verified footage analysis.

        Uses the LLM for the creative blueprint (hook, roles, pacing) when
        available; falls back to the deterministic heuristic otherwise.
        """
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        brief = input_data.get("brief", {})
        project_name = brief.get("name", "Untitled Project")

        # Unique video files with a non-zero duration that Agent 3 did not reject; near-duplicates of a
        # better clip are left out too. Each clip left out is listed with its reason.
        usable: List[Dict[str, Any]] = []
        left_out: List[Dict[str, Any]] = []
        for m in media:
            if not (m.get("duration_seconds") or {}).get("value", 0) > 0 or not (m.get("width") or {}).get("value", 0) > 0:
                continue
            if m.get("duplicate_of") is not None:
                twin = m["duplicate_of"].get("value") if isinstance(m["duplicate_of"], dict) else m["duplicate_of"]
                left_out.append({"source_file_id": m.get("sha256"), "file": os.path.basename(m.get("file_path", "")),
                                 "reason": f"duplicate of {os.path.basename(str(twin))}"})
                continue
            quality = m.get("quality") or {}
            if quality.get("verdict") == "reject":
                left_out.append({"source_file_id": m.get("sha256"), "file": os.path.basename(m.get("file_path", "")),
                                 "reason": "; ".join(quality.get("reasons") or ["rejected by the shot check"])})
            elif m.get("near_duplicate_of"):
                left_out.append({"source_file_id": m.get("sha256"), "file": os.path.basename(m.get("file_path", "")),
                                 "reason": f"near-duplicate of {m['near_duplicate_of'][:12]}"})
            else:
                usable.append(m)
        # Best measured shots first (when Agent 3 scored them), then the longest.
        usable.sort(key=lambda m: (m.get("best_shot_score") if m.get("best_shot_score") is not None else -1,
                                   (m.get("duration_seconds") or {}).get("value", 0)), reverse=True)
        notes = [f"left out {x['file']}: {x['reason']}" for x in left_out]

        # If no usable footage, produce an empty (but valid) blueprint.
        if not usable:
            return {
                "agent_id": "A03",
                "schema_version": "0.1.0",
                "summary": "No usable footage found (no unique video files with non-zero duration that passed the shot check).",
                "warnings": ["no usable footage — provide raw video files in 02_Raw_Footage"] + notes,
                "editing_blueprint": {"structure": "empty", "reason": "no usable footage", "left_out": left_out},
                "shots": [],
                "timeline_structure": {"tracks": [], "clip_count": 0},
                "scene_timing": {},
            }

        # Try the LLM first; fall back to the deterministic heuristic.
        try:
            llm = get_llm()
            if llm is not None:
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
                        # research the owner approved: facts, and labelled interpretations, legends, disputes
                        "research": input_data.get("research"),
                        # Agent 1's production plan: direction, script outline, storyboard
                        "production_plan": (input_data.get("project_intake") or {}).get("production_plan"),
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
                    output_dict["warnings"] = list(output_dict.get("warnings") or []) + notes
                    if isinstance(output_dict.get("editing_blueprint"), dict):
                        output_dict["editing_blueprint"]["left_out"] = left_out
                    return output_dict
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"A03 LLM call failed: {exc!r}; falling back to deterministic heuristic")

        # Deterministic heuristic fallback (the original Phase 3 implementation).
        plan = self._deterministic_blueprint(usable, project_name)
        plan["warnings"] += notes
        plan["editing_blueprint"]["left_out"] = left_out
        return plan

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
