"""Real A03 agent: Agent 4, video editing and storytelling.

Reads Agent 3's verified footage analysis (score, verdict, speech, camera and recording time), Agent 1's plan
(rebuilt with the research approved now, as the Plan page shows it) and the owner's manual changes from the Edit
page, and makes the edit with fixed rules (`app.editing.edit`): A-roll and B-roll, sections, cutaways,
multi-camera groups, dissolves, a highlight, a short and the missing-shot list.

The rules always make the edit, so every shot is a real file (sha256) and every time lies inside that file.
The AI provider's suggestion is kept beside the edit for the owner to read; it is not applied.

Hard rule (enforced by the schema validator): every shot's `source_file_id` is a sha256 from the media
inventory and its in and out points lie within that file's duration.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from loguru import logger

from app.agents.base import BaseAgent
from app.agents.schemas import A03Output
from app.editing.edit import build_edit
from app.planning.production import build_plan


def usable_media(media: List[Dict[str, Any]]):
    """Unique, readable videos that Agent 3 did not reject and that are not a copy of a better clip.

    Returns (usable, left_out) where each clip left out carries its reason.
    """
    usable: List[Dict[str, Any]] = []
    left_out: List[Dict[str, Any]] = []
    for m in media:
        if not (m.get("duration_seconds") or {}).get("value", 0) > 0 or not (m.get("width") or {}).get("value", 0) > 0:
            continue
        name = os.path.basename(m.get("file_path", ""))
        if m.get("duplicate_of") is not None:
            twin = m["duplicate_of"].get("value") if isinstance(m["duplicate_of"], dict) else m["duplicate_of"]
            left_out.append({"source_file_id": m.get("sha256"), "file": name, "reason": f"duplicate of {os.path.basename(str(twin))}"})
            continue
        quality = m.get("quality") or {}
        if quality.get("verdict") == "reject":
            left_out.append({"source_file_id": m.get("sha256"), "file": name,
                             "reason": "; ".join(quality.get("reasons") or ["rejected by the shot check"])})
        elif m.get("near_duplicate_of"):
            left_out.append({"source_file_id": m.get("sha256"), "file": name, "reason": f"near-duplicate of {m['near_duplicate_of'][:12]}"})
        else:
            usable.append(m)
    return usable, left_out


def _ai_suggestion(usable: List[Dict[str, Any]], brief: Dict[str, Any], plan: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The AI provider's own blueprint, kept for the owner to read. Never applied."""
    try:
        from app.ai.client import get_llm

        llm = get_llm()
        result = llm.structured(
            system_prompt=("You are the Editing & Storytelling Agent. Suggest a hook, shot roles and pacing for the edit. "
                           "Use only the sha256 values given; never invent a timecode outside a file's duration."),
            user_prompt=f"Project: {brief.get('name', 'project')}",
            output_model=A03Output,
            facts={"media_inventory": usable, "name": brief.get("name", "Untitled Project"),
                   "target_duration": brief.get("target_duration", 60), "production_plan": plan},
        )
        if result.ok and result.output:
            provider = getattr(llm, "name", "unknown")
            return {"blueprint": result.output.model_dump().get("editing_blueprint"), "applied": False, "provider": provider,
                    "note": "the test provider: made up, not a real suggestion" if provider == "mock" else None}
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"A03 AI suggestion failed: {exc!r}")
    return None


class A03Real(BaseAgent):
    AGENT_ID = "A03"
    USES_AI = True
    OUTPUT_MODEL = A03Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        brief = input_data.get("brief", {})
        usable, left_out = usable_media(media)
        notes = [f"left out {x['file']}: {x['reason']}" for x in left_out]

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

        # Agent 1's plan with the research approved now (step 1 runs before any research can be approved).
        plan = build_plan(brief, input_data.get("research"))
        overrides = input_data.get("edit_overrides") or {}
        target = brief.get("target_duration") or (plan.get("direction") or {}).get("length_seconds")
        edit = build_edit(usable, plan, overrides, float(target) if target else None)
        main = edit["main"]
        left_out = left_out + edit["left_out_by_you"]
        notes = [f"left out {x['file']}: {x['reason']}" for x in left_out]

        # Something to look at: clips left out and missing shots. Notes on the highlight, the short and
        # dissolves are in the edit itself (Edit page).
        warnings = list(notes) + [f"missing shots for {m['title']}: {m['reason']}" for m in edit["missing_shots"]]
        sections = {s["id"]: s for s in edit["sections"]}
        opening = (sections.get("hook") or {}).get("seconds", 0.0)
        closing = (sections.get("closing") or {}).get("seconds", 0.0)
        a_roll = sum(1 for c in edit["clips"] if c["role"] == "A-roll")
        summary = (
            f"Edit of {main['seconds']:.1f} s in {len(edit['sections'])} sections from {len(edit['clips'])} clips "
            f"({a_roll} A-roll, {len(edit['clips']) - a_roll} B-roll); {len(main['tracks']['V2'])} cutaways, "
            f"{len(main['transitions'])} dissolves, {len(edit['multicam'])} multi-camera group(s). "
            f"Highlight {edit['highlight']['seconds']:.0f} s, short {edit['short']['seconds']:.0f} s. "
            f"Missing shots: {len(edit['missing_shots'])}."
        )
        blueprint = {
            "structure": " → ".join(s["title"] for s in edit["sections"]),
            "hook_end_seconds": round(opening, 3),
            "closing_start_seconds": round(main["seconds"] - closing, 3),
            "target_duration": round(main["seconds"], 3),
            "left_out": left_out,
            "edit": edit,
        }
        suggestion = _ai_suggestion(usable, brief, plan)
        if suggestion:
            blueprint["ai_suggestion"] = suggestion
        return {
            "agent_id": "A03",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": warnings,
            "editing_blueprint": blueprint,
            "shots": main["shots"],
            "timeline_structure": {
                "tracks": ["V1", "V2", "A1"],
                "clip_count": len(main["tracks"]["V1"]) + len(main["tracks"]["V2"]),
                "total_duration_seconds": round(main["seconds"], 3),
            },
            "scene_timing": {
                "opening": round(opening, 3),
                "main": round(main["seconds"] - opening - closing, 3),
                "closing": round(closing, 3),
            },
        }
