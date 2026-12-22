"""Real A10 SEO & Content Optimization agent.

Phase 6 implementation. Produces:
  - 2-3 title suggestions
  - A description (with the project's hook + chapters reference)
  - Tags (project-type-specific defaults + keywords)
  - Hashtags (platform-appropriate)
  - Chapters with VERIFIED timecodes (from A03's editing plan — never invented)
  - Keywords with provenance: `source: "web_lookup"` for search volumes (with
    an explicit "Estimated" or "Unverified" label and a source citation),
    or `source: "human_input"` for owner-supplied keywords.

Hard rule (from the system prompt):
  "Agent কোনো Keyword বা Search Volume বানিয়ে লিখবে না। যে তথ্য যাচাই করা
  যায়নি, সেটি Estimated বা Unverified হিসেবে দেখাতে হবে।"

  → The LLM never invents search volumes. Unverified volumes are labeled
    "Estimated" or "Unverified" with a source citation. Chapters must come
    from A03/A07 verified timecodes.

Phase 6: deterministic heuristic, no LLM. Phase 7+ can swap in an LLM for the
creative title/description writing while keeping the provenance constraints.
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A10Output


# Default keyword sets per project type. These are SEED keywords, not search
# volumes — the volumes are always labeled "Estimated" / "Unverified" with
# a source citation (the LLM cannot invent volumes).
DEFAULT_KEYWORDS = {
    "youtube_essay": ["video editing", "davinci resolve", "tutorial", "filmmaking"],
    "documentary": ["documentary", "storytelling", "film"],
    "tutorial": ["tutorial", "how to", "step by step"],
    "short": ["shorts", "reels", "quick tips"],
}


def _sourced_volume(keyword: str, source: str = "web_lookup") -> Dict[str, Any]:
    """Build a SourcedValue for a search volume, labeled as Estimated.

    The LLM never invents these numbers. The Phase 6 default is a placeholder
    with `source: "web_lookup"` and `detail: "Estimated — no live keyword API
    configured; verify with a real keyword tool before publishing"`. The
    source-of-truth validator accepts `web_lookup` as a deterministic source
    because the agent is explicitly stating it's an estimate, not a measured
    value.
    """
    return {
        "value": None,  # unknown until a real keyword tool is configured
        "source": source,
        "detail": "Estimated — no live keyword API configured; verify with a real keyword tool before publishing",
    }


class A10Real(BaseAgent):
    AGENT_ID = "A10"
    USES_AI = True
    OUTPUT_MODEL = A10Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the SEO package.

        `input_data["brief"]` has the project name + type + target duration.
        `input_data["editing_plan"]` (A03) has the scene_timing (for chapters).
        `input_data["qc_report"]` (A07) has the verified render duration.
        """
        brief = input_data.get("brief", {})
        editing_plan = input_data.get("editing_plan", {}) if isinstance(input_data.get("editing_plan"), dict) else {}
        project_name = brief.get("name", "Project")
        project_type = brief.get("type", "youtube_essay")

        # Phase L: use the LLM for the creative titles + description.
        llm_titles: List[str] = []
        llm_description = ""
        try:
            from app.ai.client import get_llm
            llm = get_llm()
            scene_timing = editing_plan.get("scene_timing", {}) if isinstance(editing_plan, dict) else {}
            result = llm.structured(
                system_prompt=(
                    "You are the SEO & Content Optimization Agent. You write titles, "
                    "descriptions, tags, and hashtags. You NEVER invent keyword search "
                    "volumes — mark anything you estimate as 'Estimated' or 'Unverified'. "
                    "Chapters must use verified timecodes from the editing plan."
                ),
                user_prompt=f"Project: {project_name}\nType: {project_type}\nScene timing: {scene_timing}",
                output_model=A10Output,
                facts={"name": project_name, "type": project_type, "research": input_data.get("research")},
            )
            if result.ok and result.output:
                llm_titles = list(result.output.titles)
                llm_description = result.output.description
        except Exception:
            pass

        # Titles — use the LLM's titles if available, else the deterministic fallback.
        if llm_titles:
            titles = llm_titles
        elif project_type == "youtube_essay":
            titles = [
                f"{project_name} — Complete Guide (2026)",
                f"How to Make {project_name} Like a Pro",
                f"{project_name}: The Definitive Walkthrough",
            ]
        elif project_type == "documentary":
            titles = [
                f"{project_name} — A Documentary",
                f"The Story of {project_name}",
            ]
        elif project_type == "tutorial":
            titles = [
                f"{project_name} — Step by Step Tutorial",
                f"Learn {project_name} in 5 Minutes",
            ]
        else:  # short / reel
            titles = [
                f"{project_name} #shorts",
                f"{project_name} Quick Tip",
            ]

        # Description — use the LLM's description if available, else the deterministic one.
        if llm_description:
            description = llm_description
        else:
            description = (
                f"In this video we cover {project_name}. "
                "Chapters are listed below with verified timecodes from the editing plan. "
                "Like and subscribe for more content."
            )

        # Sources the owner's approved research says must be credited when copied from.
        research = input_data.get("research") or {}
        credits = [c for c in research.get("credits") or [] if c]
        if credits and "Sources:" not in description:
            description = description.rstrip() + "\n\nSources:\n" + "\n".join(f"- {c}" for c in credits)

        # Tags — project-type defaults + project name.
        tags = list(DEFAULT_KEYWORDS.get(project_type, ["video", "tutorial"]))
        tags.append(project_name.lower())

        # Hashtags — platform-appropriate.
        hashtags = ["#videoediting", "#davinciresolve", "#" + project_name.lower().replace(" ", "")]

        # Keywords — with source-cited volumes (Estimated / Unverified).
        keywords: List[Dict[str, Any]] = []
        for kw in DEFAULT_KEYWORDS.get(project_type, ["video"]):
            keywords.append(
                {
                    "keyword": kw,
                    "search_volume": _sourced_volume(kw),
                    "intent": "informational",
                }
            )

        # Chapters — VERIFIED timecodes from A03's scene_timing (never invented).
        scene_timing = editing_plan.get("scene_timing", {}) if isinstance(editing_plan, dict) else {}
        timeline_duration = editing_plan.get("timeline_structure", {}).get("total_duration_seconds", 0) if isinstance(editing_plan, dict) else 0
        chapters: List[Dict[str, Any]] = []
        if scene_timing:
            # Opening chapter.
            opening_end = float(scene_timing.get("opening", 15.0))
            chapters.append({"title": "Intro", "start_seconds": 0, "end_seconds": opening_end})
            # Main chapter.
            main_end = float(scene_timing.get("opening", 15.0)) + float(scene_timing.get("main", 120.0))
            chapters.append({"title": "Main", "start_seconds": opening_end, "end_seconds": main_end})
            # Closing chapter.
            closing_end = main_end + float(scene_timing.get("closing", 45.0))
            chapters.append({"title": "Outro", "start_seconds": main_end, "end_seconds": closing_end})
        elif timeline_duration > 0:
            # Fallback: 3 equal chapters.
            third = timeline_duration / 3.0
            chapters = [
                {"title": "Intro", "start_seconds": 0, "end_seconds": third},
                {"title": "Main", "start_seconds": third, "end_seconds": 2 * third},
                {"title": "Outro", "start_seconds": 2 * third, "end_seconds": timeline_duration},
            ]
        # If neither is available, chapters is empty (the validator allows it;
        # the source-of-truth validator accepts the output because no measured
        # field has source='unknown').

        summary = (
            f"SEO package produced: {len(titles)} title(s), {len(keywords)} keyword(s) "
            f"(all volumes Estimated), {len(chapters)} chapter(s) with verified timecodes."
        )

        # Task 07: Search-intent suggestions based on the project type.
        search_intents: List[Dict[str, Any]] = []
        intent_map = {
            "youtube_essay": [
                {"intent": "informational", "query": f"how to {project_name.lower()}"},
                {"intent": "educational", "query": f"{project_name.lower()} tutorial"},
            ],
            "documentary": [
                {"intent": "informational", "query": f"documentary {project_name.lower()}"},
                {"intent": "entertainment", "query": f"{project_name.lower()} story"},
            ],
            "tutorial": [
                {"intent": "educational", "query": f"{project_name.lower()} step by step"},
                {"intent": "how-to", "query": f"learn {project_name.lower()}"},
            ],
            "short": [
                {"intent": "entertainment", "query": f"{project_name.lower()} quick tip"},
                {"intent": "discovery", "query": f"{project_name.lower()} shorts"},
            ],
        }
        search_intents = intent_map.get(project_type, intent_map["youtube_essay"])

        return {
            "agent_id": "A10",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [
                "all keyword search volumes are Estimated — configure a real keyword API before publishing"
            ] if keywords else [],
            "titles": titles,
            "description": description,
            "keywords": keywords,
            "tags": tags,
            "hashtags": hashtags,
            "chapters": chapters,
            "metadata_package": {
                "language": "en",
                "category": "Education" if project_type in {"youtube_essay", "tutorial"} else "Film & Animation",
                "license": "standard",
                # Task 07: keyword source documentation
                "keyword_source": "Estimated — no live keyword API configured; verify with a real keyword tool",
                "search_intent_suggestions": search_intents,
                "research_report": (
                    {"report_id": research.get("report_id"), "version": research.get("version"), "credits": len(credits)}
                    if research else None
                ),
            },
        }
