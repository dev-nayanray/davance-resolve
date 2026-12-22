"""Agent 1's production plan: direction, script outline, storyboard and schedule.

Built by rules from the brief and the research the owner approved. The script never states a fact that is not an
approved research finding: every factual line names the finding it comes from, interpretations are attributed,
legends are told as legends and disputed claims as disputed. Without approved research the script says what is
missing instead of filling the gap. An AI provider, when one is chosen, may only reword lines and add creative
notes on top of this plan.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.workflow.stages import STAGE_AGENTS, VIDEO_STAGES, WorkflowStage

TONES = {
    "documentary": "calm, observational, respectful of the place and its people",
    "youtube_essay": "clear, curious and direct, one idea per section",
    "short": "fast and visual, one point only",
    "commercial": "confident and warm, product first",
}
TOPIC_ORDER = ("location", "history", "nature", "science", "general")
TOPIC_TITLES = {"location": "The place", "history": "History", "nature": "Nature and wildlife", "science": "Science", "general": "More to know"}
TOPIC_SHOTS = {
    "location": ["establishing wide shot", "aerial or high view, if allowed", "street level detail"],
    "history": ["historic site or monument", "archive pictures (with licence)", "detail of old craft or text"],
    "nature": ["wildlife or plants, long lens", "landscape wide", "close detail (water, leaves, light)"],
    "science": ["explaining graphic or map", "measuring or field work", "close-up of the subject"],
    "general": ["B-roll that matches the line"],
}
APPROVAL_STAGES = {
    WorkflowStage.EDITING_PLAN_APPROVAL, WorkflowStage.COLOR_APPROVAL, WorkflowStage.AUDIO_APPROVAL,
    WorkflowStage.FINAL_RIGHTS_REVIEW, WorkflowStage.FINAL_RENDER_APPROVAL, WorkflowStage.PACKAGE_APPROVAL,
    WorkflowStage.PUBLISH_APPROVAL,
}


def _seconds(total: float, share: float) -> float:
    return round(total * share, 1)


def _line(kind: str, item: Dict[str, Any]) -> Dict[str, Any]:
    text = item["text"].rstrip(".")
    spoken = {
        "fact": f"{text}.",
        "interpretation": f"Researchers suggest this: {text}." if not text.lower().startswith(("scholars", "some historians", "researchers", "historians")) else f"{text}.",
        "legend": f"Local tradition tells a story: {text}." if "legend" not in text.lower() else f"{text}.",
        "disputed": f"Not everyone agrees: {text}.",
    }[kind]
    return {"kind": kind, "text": spoken, "finding": item["id"], "sources": item.get("sources") or []}


def build_plan(brief: Dict[str, Any], research: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    name = brief.get("name") or "Untitled project"
    project_type = brief.get("type") or "youtube_essay"
    total = float(brief.get("target_duration") or 60)
    warnings: List[str] = []

    direction = {
        "title": name,
        "goal": brief.get("goal") or brief.get("description") or f"Tell the story of {name} clearly, using only checked facts.",
        "audience": brief.get("audience") or "general viewers; no prior knowledge assumed",
        "tone": TONES.get(project_type, TONES["youtube_essay"]),
        "length_seconds": total,
        "format": {"aspect_ratio": brief.get("aspect_ratio"), "frame_rate": brief.get("frame_rate"), "resolution": brief.get("resolution"),
                   "platforms": sorted(k for k, v in (brief.get("target_platforms") or {}).items() if v)},
        "research_report": {"report_id": research["report_id"], "version": research["version"]} if research else None,
    }

    # Group the approved findings by topic, in a fixed order.
    groups: Dict[str, List[Dict[str, Any]]] = {}
    if research:
        for kind, key in (("fact", "facts"), ("interpretation", "interpretations"), ("legend", "legends"), ("disputed", "disputed")):
            for item in research.get(key) or []:
                groups.setdefault(item.get("topic") or "general", []).append(_line(kind, item))
    topics = [t for t in TOPIC_ORDER if groups.get(t)]
    # The hook opens with the first fact; it is said once, so it leaves its topic section.
    hook_lines: List[Dict[str, Any]] = []
    first = next(((t, line) for t in topics for line in groups[t] if line["kind"] == "fact"), None)
    if first:
        hook_lines = [first[1]]
        groups[first[0]].remove(first[1])
        topics = [t for t in topics if groups[t]]

    sections: List[Dict[str, Any]] = []
    sections.append({"id": "hook", "title": "Hook", "seconds": _seconds(total, 0.1), "lines": hook_lines,
                     "purpose": "one striking picture and one question"})
    if topics:
        share = 0.75 / len(topics)
        for topic in topics:
            sections.append({"id": topic, "title": TOPIC_TITLES[topic], "seconds": _seconds(total, share), "lines": groups[topic][:6],
                             "purpose": f"what the checked research says about {TOPIC_TITLES[topic].lower()}"})
    elif hook_lines:
        sections.append({"id": "main", "title": "Main part", "seconds": _seconds(total, 0.75), "lines": [],
                         "purpose": "the research has one fact so far: add sources, or write the narration yourself"})
    else:
        sections.append({"id": "main", "title": "Main part", "seconds": _seconds(total, 0.75), "lines": [],
                         "purpose": "needs approved research or your own script"})
        warnings.append("No approved research yet: the script has no factual lines. Approve a research report and the plan "
                        "uses it, or write the narration yourself.")
    sections.append({"id": "closing", "title": "Closing", "seconds": _seconds(total, 0.15), "lines": [], "purpose": "return to the opening picture; credits"})

    storyboard = []
    for number, section in enumerate(sections, start=1):
        shots = TOPIC_SHOTS.get(section["id"]) or (["the strongest shot of the project"] if section["id"] == "hook" else
                                                   ["calm closing wide shot"] if section["id"] == "closing" else TOPIC_SHOTS["general"])
        storyboard.append({"panel": number, "section": section["title"], "seconds": section["seconds"], "shots_needed": shots,
                           "narration": " ".join(line["text"] for line in section["lines"]) or None})

    schedule = []
    for stage in VIDEO_STAGES:
        agents = STAGE_AGENTS.get(stage) or []
        step_name = stage.name.replace("_", " ").lower().capitalize()
        step_name = step_name.replace("Seo", "SEO").replace(" qc", " QC").replace("Pre render", "Pre-render").replace("Post render", "Post-render")
        schedule.append({"step": int(stage), "name": step_name,
                         "done_by": ", ".join(agents) if agents else "you",
                         "your_approval": stage in APPROVAL_STAGES})

    credits = list((research or {}).get("credits") or [])
    return {
        "made_by": "rules",
        "direction": direction,
        "script": {"sections": sections, "rule": (research or {}).get("rule"), "credits": credits},
        "storyboard": storyboard,
        "schedule": schedule,
        "warnings": warnings,
    }
