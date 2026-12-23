"""Agent 10, SEO & Publishing, with Agent 11's audience report.

Builds the publishing package from the project itself (see app.publishing.package):
  - titles from your title, the places and people you named, the project's strongest phrases and its first words;
  - a description from the plan's goal, what is said, chapters, people, places and credits;
  - keywords found in the project's own text, each saying where; search volume is unknown (no keyword tool);
  - chapters from the edit's sections at their real times, checked against YouTube's rules.

Your changes from the Review page (title, description, tags, chapter names, words to require or avoid, keywords to
add or leave out) are applied on every run. An AI provider may only suggest text, kept apart and marked; the free
mock provider's placeholder text is never used.

Agent 11's audience report (hooks, retention risks, highlights, short-video ideas) is added as estimates from the
cut; performance and engagement are not available without an analytics account.
"""
from __future__ import annotations

from typing import Any, Dict

from app.agents.base import BaseAgent
from app.agents.schemas import A10Output
from app.publishing.changes import LABELS
from app.publishing.growth import audience_report
from app.publishing.package import build_package


class A10Real(BaseAgent):
    AGENT_ID = "A10"
    USES_AI = True
    OUTPUT_MODEL = A10Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        brief = input_data.get("brief") or {}
        project_type = brief.get("type", "youtube_essay")
        changes = input_data.get("package_changes") or {}
        package = build_package(input_data, changes)

        audio_plan = input_data.get("audio_plan") or {}
        cues = (((audio_plan.get("subtitles") or {}).get("main") or {}).get("cues")) or []
        render = input_data.get("render_metadata") or {}
        report = audience_report(input_data.get("editing_plan") or {}, cues,
                                 [k["keyword"] for k in package["keywords"]], render.get("duration_seconds"))

        research = input_data.get("research") or {}
        chapters = package["chapters"]
        summary = (
            f"Package from the project's content: {len(package['titles'])} title(s), "
            f"{len(package['keywords'])} keyword(s) (search volume unknown), "
            + (f"{len(chapters)} chapter(s) at the edit's real times" if package["chapter_check"].get("ready")
               else "no chapters (" + "; ".join(package["chapter_check"].get("reasons") or []) + ")")
            + f"; audience report with {len(report['retention_risks'])} risk(s) and "
              f"{len(report['shorts_ideas'])} short idea(s), as estimates."
        )
        if package["changes_applied"]:
            summary += " Your changes applied: " + ", ".join(LABELS.get(c, c) for c in package["changes_applied"]) + "."

        return {
            "agent_id": "A10",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": package["warnings"],
            "notes": package["notes"] + [f"audience report: {n}" for n in report["notes"]],
            "titles": package["titles"],
            "chosen_title": package["chosen_title"],
            "title_sources": package["title_sources"],
            "description": package["description"],
            "description_source": package["description_source"],
            "keywords": package["keywords"],
            "tags": package["tags"],
            "tags_source": package["tags_source"],
            "hashtags": package["hashtags"],
            "chapters": chapters,
            "chapter_check": package["chapter_check"],
            "limits": package["limits"],
            "ai_suggestion": package["ai_suggestion"],
            "changes_applied": package["changes_applied"],
            "audience_report": report,
            "metadata_package": {
                "language": brief.get("language") or "en",
                "category": "Education" if project_type in {"youtube_essay", "tutorial"} else "Film & Animation",
                "license": "standard",
                "keyword_source": "the project's own words; search volume unknown (no keyword tool is connected)",
                # Searches to try by hand on the platform: the project's own keywords, not guessed queries.
                "search_intent_suggestions": package["search_suggestions"],
                "research_report": (
                    {"report_id": research.get("report_id"), "version": research.get("version"),
                     "credits": len(research.get("credits") or [])}
                    if research else None
                ),
            },
        }
