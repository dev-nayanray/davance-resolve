"""Chapters from the edit: the sections of the main cut at their real times.

YouTube shows chapters only when the first one starts at 0:00, there are at least three, and each lasts at least
10 seconds. A section shorter than that joins its neighbour (a short hook joins the chapter after it). When the cut
cannot make three chapters of 10 s, there are no chapters, and the reason is given; nothing is invented to fill them.

Names: your own name for a chapter wins. Otherwise the section's name from the plan; a place you tied to that
section is added. A plain "Main part" or "Closing" gets the first words spoken in that chapter, when there are any.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MIN_CHAPTER = 10.0
MIN_CHAPTERS = 3
GENERIC = {"hook": "Opening", "main": "Main part", "closing": "Closing"}
_GENERIC_TITLES = {"hook", "opening", "main part", "main", "closing", "intro", "outro"}


def timecode(seconds: float) -> str:
    whole = int(round(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def edit_sections(editing_plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The main cut's sections in order, each with its real start and length in the cut."""
    blueprint = editing_plan.get("editing_blueprint") or {}
    edit = blueprint.get("edit") or {}
    sections = [s for s in edit.get("sections") or [] if float(s.get("seconds") or 0) > 0]
    if not sections:
        timing = editing_plan.get("scene_timing") or {}
        sections = [{"id": key, "title": GENERIC.get(key, key.title()), "seconds": float(timing[key])}
                    for key in ("opening", "main", "closing") if float(timing.get(key) or 0) > 0]
        for section in sections:
            section["id"] = {"opening": "hook"}.get(section["id"], section["id"])
    start = 0.0
    out = []
    for section in sections:
        seconds = float(section["seconds"])
        out.append({"id": section["id"], "title": section.get("title") or GENERIC.get(section["id"], section["id"]),
                    "start": round(start, 3), "end": round(start + seconds, 3)})
        start += seconds
    return out


def _phrase(text: str, limit: int = 40) -> str:
    text = text.strip().rstrip(".!?")
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def _name(chapter: Dict[str, Any], places: List[Dict[str, Any]], cues: List[Dict[str, Any]]) -> tuple[str, str]:
    ids = chapter["sections"]
    title = chapter["title"]
    tied = [p["name"] for p in places if p.get("section") in ids and p.get("name")]
    if title.lower() in _GENERIC_TITLES:
        spoken = [c for c in cues if chapter["start"] - 0.05 <= float(c["start"]) < chapter["end"]]
        if spoken:
            return _phrase(spoken[0]["text"]), "the first words spoken in this chapter"
        if tied:
            return tied[0], "the place you gave for this section"
        return GENERIC.get(title.lower(), title), "the section of the edit"
    if tied and tied[0].lower() not in title.lower():
        return f"{title}: {tied[0]}", "the plan's section and the place you gave for it"
    return title, "the plan's section"


def _merge(chapters: List[Dict[str, Any]], notes: List[str]) -> None:
    """Join every chapter shorter than MIN_CHAPTER to a neighbour, shortest first."""
    while len(chapters) > 1:
        short = [c for c in chapters if c["end"] - c["start"] < MIN_CHAPTER]
        if not short:
            return
        item = min(short, key=lambda c: c["end"] - c["start"])
        i = chapters.index(item)
        if i == 0:
            j = 1
        elif i == len(chapters) - 1:
            j = i - 1
        else:
            before, after = chapters[i - 1], chapters[i + 1]
            j = i - 1 if (before["end"] - before["start"]) <= (after["end"] - after["start"]) else i + 1
        other = chapters[j]
        first, second = (item, other) if i < j else (other, item)
        # The longer part names the joined chapter.
        keep = other if (other["end"] - other["start"]) >= (item["end"] - item["start"]) else item
        joined = {"title": keep["title"], "start": first["start"], "end": second["end"],
                  "sections": first["sections"] + second["sections"]}
        notes.append(f"'{item['title']}' ({item['end'] - item['start']:.1f} s) is shorter than {MIN_CHAPTER:.0f} s, "
                     f"so it joins '{other['title']}'")
        lo = min(i, j)
        chapters[lo:lo + 2] = [joined]


def build_chapters(editing_plan: Dict[str, Any], duration: Optional[float], places: List[Dict[str, Any]],
                   cues: List[Dict[str, Any]], renamed: Dict[str, str]) -> Dict[str, Any]:
    """Chapters for the main cut, with YouTube's check. `renamed`: your names, by the id of a chapter's first section."""
    sections = edit_sections(editing_plan)
    notes: List[str] = []
    if not sections:
        return {"chapters": [], "youtube": {"ready": False, "reasons": ["the edit has no sections yet"]}, "notes": notes}
    total = sections[-1]["end"]
    if duration and abs(duration - total) > 0.5:
        notes.append(f"the render is {duration:.1f} s and the edit's sections add up to {total:.1f} s; "
                     "the last chapter ends with the render")
    if duration:
        sections[-1]["end"] = round(float(duration), 3)
    chapters = [{"title": s["title"], "start": s["start"], "end": s["end"], "sections": [s["id"]]} for s in sections]
    _merge(chapters, notes)

    out = []
    for chapter in chapters:
        own = renamed.get(chapter["sections"][0])
        if own:
            title, source = own, "your name for this chapter"
        else:
            title, source = _name(chapter, places, cues)
        out.append({"title": title, "start_seconds": round(chapter["start"], 2), "end_seconds": round(chapter["end"], 2),
                    "timecode": timecode(chapter["start"]), "sections": chapter["sections"], "title_source": source})

    reasons = []
    if out and out[0]["start_seconds"] != 0:
        reasons.append("the first chapter must start at 0:00")
    if len(out) < MIN_CHAPTERS:
        reasons.append(f"the cut ({out[-1]['end_seconds']:.0f} s) makes {len(out)} chapter(s) of at least "
                       f"{MIN_CHAPTER:.0f} s; YouTube needs {MIN_CHAPTERS}")
    short = [c["title"] for c in out if c["end_seconds"] - c["start_seconds"] < MIN_CHAPTER]
    if short:
        reasons.append("shorter than 10 s: " + ", ".join(short))
    return {"chapters": out, "youtube": {"ready": not reasons, "reasons": reasons}, "notes": notes}


def description_lines(chapters: List[Dict[str, Any]]) -> List[str]:
    return [f"{c['timecode']} {c['title']}" for c in chapters]
