"""Real A05 Fusion & Motion Graphics agent.

Phase 4 implementation. Produces a deterministic Fusion composition plan:

  - Title animation (intro / outro)
  - Lower thirds
  - Logo animation
  - Motion graphics plan
  - Reusable template recommendations from a built-in allow-list

The Fusion template names are restricted to a built-in `KNOWN_FUSION_TEMPLATES`
allow-list. The LLM cannot invent template names; the controller verifies
each template on-station before inserting it into the live project.

Phase 4: deterministic heuristic, no LLM. Phase 5+ can swap in an LLM for the
creative design while keeping the template allow-list enforced.
"""
from __future__ import annotations

import os
import tempfile
from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A05Output


# Fusion template allow-list. "origin" is where the template is expected to
# come from; none has been checked in Resolve yet. Templates are built in or owner-supplied
# (in 06_AI_AsSETS/templates/). The LLM cannot invent template names that
# aren't in this list.
KNOWN_FUSION_TEMPLATES = {
    "Title01-FadeIn": {"type": "title", "duration_frames": 60, "origin": "built-in"},
    "Title02-SlideLeft": {"type": "title", "duration_frames": 90, "origin": "built-in"},
    "LowerThird01-LeftBar": {"type": "lower_third", "duration_frames": 120, "origin": "built-in"},
    "LowerThird02-Underline": {"type": "lower_third", "duration_frames": 120, "origin": "built-in"},
    "Logo01-SpinIn": {"type": "logo", "duration_frames": 90, "origin": "built-in"},
    "Logo02-FadeScale": {"type": "logo", "duration_frames": 60, "origin": "built-in"},
    "Intro01-TitleCard": {"type": "intro", "duration_frames": 120, "origin": "built-in"},
    "Outro01-EndCard": {"type": "outro", "duration_frames": 120, "origin": "built-in"},
    "Map01-PinDrop": {"type": "map", "duration_frames": 90, "origin": "owner-supplied"},
    "TextAnimation01-TypeWriter": {"type": "text_animation", "duration_frames": 180, "origin": "built-in"},
}


def is_known_template(name: str) -> bool:
    """Return True if the Fusion template name is in the allow-list."""
    return name in KNOWN_FUSION_TEMPLATES


class A05Real(BaseAgent):
    AGENT_ID = "A05"
    OUTPUT_MODEL = A05Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A05 Fusion & motion graphics plan from the editing plan + brief.

        `input_data["editing_plan"]` is the A03 output (for shot context).
        `input_data["brief"]` has the project type + brand info.
        """
        brief = input_data.get("brief", {})
        editing_plan = input_data.get("editing_plan", {})
        project_type = brief.get("type", "youtube_essay")
        project_name = brief.get("name", "Project")

        # Heuristic template selection based on project type.
        # Phase 4: deterministic. Phase 5+: LLM can refine.
        if project_type == "youtube_essay":
            intro_template = "Intro01-TitleCard"
            outro_template = "Outro01-EndCard"
            title_template = "Title01-FadeIn"
            lower_third_template = "LowerThird01-LeftBar"
        elif project_type in {"documentary", "tutorial"}:
            intro_template = "Title02-SlideLeft"
            outro_template = "Outro01-EndCard"
            title_template = "Title01-FadeIn"
            lower_third_template = "LowerThird02-Underline"
        else:  # short / reel
            intro_template = "Title01-FadeIn"
            outro_template = "Outro01-EndCard"
            title_template = "Title01-FadeIn"
            lower_third_template = "LowerThird01-LeftBar"

        # Verify the chosen templates are in the allow-list (defense in depth).
        chosen = [
            t for t in [intro_template, outro_template, title_template, lower_third_template]
            if is_known_template(t)
        ]

        # Recommendations: include the chosen templates + 1 alternate each.
        recommendations: List[Dict[str, Any]] = []
        for name in chosen:
            info = KNOWN_FUSION_TEMPLATES[name]
            recommendations.append(
                {
                    "template_id": name,
                    "type": info["type"],
                    "duration_frames": info["duration_frames"],
                    "origin": info["origin"],
                    "verified": False,  # not yet checked in Resolve (Phase 4)
                    "purpose": "primary",
                }
            )
        # Add 1 alternate lower-third (for owner choice).
        alternates = [t for t in KNOWN_FUSION_TEMPLATES if KNOWN_FUSION_TEMPLATES[t]["type"] == "lower_third" and t not in chosen]
        if alternates:
            alt = alternates[0]
            info = KNOWN_FUSION_TEMPLATES[alt]
            recommendations.append(
                {
                    "template_id": alt,
                    "type": info["type"],
                    "duration_frames": info["duration_frames"],
                    "origin": info["origin"],
                    "verified": False,  # not yet checked in Resolve (Phase 4)
                    "purpose": "alternate",
                }
            )

        # Title design: derived from the project name + project type.
        title_design = {
            "text": project_name,
            "font": "Inter",
            "size": 72,
            "color": "#FFFFFF",
            "background": "#000000" if project_type == "youtube_essay" else "#1e293b",
        }

        # Motion graphics plan: intro at frame 0, lower thirds at scene boundaries,
        # outro in the last 4s (120 frames at 30fps).
        timeline_structure = editing_plan.get("timeline_structure", {}) if isinstance(editing_plan, dict) else {}
        scene_timing = editing_plan.get("scene_timing", {}) if isinstance(editing_plan, dict) else {}
        mg_plan: Dict[str, Any] = {
            "intro": {"template": intro_template, "start_frame": 0, "duration_frames": KNOWN_FUSION_TEMPLATES[intro_template]["duration_frames"]},
            "outro": {"template": outro_template, "start_frame_minus_offset": 120, "duration_frames": KNOWN_FUSION_TEMPLATES[outro_template]["duration_frames"]},
            "lower_thirds": [
                {"template": lower_third_template, "at_seconds": scene_timing.get("main", 15.0), "duration_frames": 120}
            ],
        }

        # Phase 8: the graphics themselves, drawn for each cut and timed from the edit.
        from app.graphics.plan import build_graphics

        root = input_data.get("project_root") or os.path.join(tempfile.gettempdir(), "davance_graphics")
        out_dir = os.path.join(root, "06_AI_Assets", "graphics",
                               f"task_{input_data.get('task_id') or 'manual'}")
        drawn = build_graphics(input_data, out_dir)
        main_graphics = drawn["graphics"].get("main") or []
        thirds = [g for g in main_graphics if g["kind"] == "lower_third"]
        if thirds:
            mg_plan["lower_thirds"] = [{"template": lower_third_template, "at_seconds": g["start"], "text": g["text"],
                                        "duration_seconds": round(g["end"] - g["start"], 3)} for g in thirds]
        else:
            mg_plan["lower_thirds"] = []

        summary = (
            f"{sum(len(v) for v in drawn['graphics'].values())} graphic(s) drawn for {len(drawn['graphics'])} cut(s). "
            f"Fusion plan produced for {project_type}: "
            f"intro={intro_template}, outro={outro_template}, title={title_template}, "
            f"lower_third={lower_third_template}."
        )

        return {
            "agent_id": "A05",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": ["Fusion templates have not been verified in DaVinci Resolve; check them before the final render."]
            + drawn["notes"],
            "graphics": drawn["graphics"],
            "graphics_notes": drawn["notes"],
            "graphics_checks": drawn["checks"],
            "manual_steps": drawn["manual_steps"],
            "credits": drawn["credits"],
            "fusion_workflow": {
                "intro_template": intro_template,
                "outro_template": outro_template,
                "title_template": title_template,
                "lower_third_template": lower_third_template,
                "node_count": len(chosen),
                "templates_verified": False,
            },
            "motion_graphics_plan": mg_plan,
            "title_design": title_design,
            "template_recommendations": recommendations,
        }
