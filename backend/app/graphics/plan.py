"""Where the graphics go in each cut, worked out from the edit and the brief, and drawn."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from app.editing.edit import A_ROLL
from app.graphics import cards
from app.render.presets import get_preset

KIND_PRESETS = {"main": None, "highlight": "highlight_16x9", "short": "shorts_9x16"}
TITLE_SECONDS = 4.0
LOWER_THIRD_SECONDS = 4.5
LOCATION_SECONDS = 4.0
END_CARD_SECONDS = 5.0
END_CARD_SHORTEST_CUT = 20.0
CLEARED_WITH_ATTRIBUTION = "CLEARED_WITH_ATTRIBUTION"


def _credits(brief: Dict[str, Any], rights_report: List[Dict[str, Any]]) -> List[str]:
    lines = [str(c) for c in brief.get("credits") or [] if str(c).strip()]
    for row in rights_report or []:
        if row.get("rights_state") == CLEARED_WITH_ATTRIBUTION or row.get("attribution_required"):
            name = os.path.basename(str(row.get("asset_ref") or "").replace("\\", "/"))
            line = f"{name} — {row.get('license_type') or 'licence'}"
            if line not in lines:
                lines.append(line)
    return lines


def _matches(person: Dict[str, Any], event: Dict[str, Any], cameras: Dict[str, Optional[str]]) -> bool:
    match = str(person.get("match") or "").strip().lower()
    if not match:
        return False
    camera = (cameras.get(event.get("source_file_id")) or "").lower()
    return match in str(event.get("file") or "").lower() or (bool(camera) and match in camera)


def build_graphics(input_data: Dict[str, Any], out_dir: str) -> Dict[str, Any]:
    brief = input_data.get("brief") or {}
    blueprint = (input_data.get("editing_plan") or {}).get("editing_blueprint") or {}
    edit = blueprint.get("edit") or {}
    cameras = {c.get("source_file_id"): c.get("camera") for c in edit.get("clips") or []}
    title = str(brief.get("title") or brief.get("name") or "Untitled")
    people = [p for p in brief.get("people") or [] if isinstance(p, dict) and p.get("name")]
    locations = [loc for loc in brief.get("locations") or [] if isinstance(loc, dict) and loc.get("name")]
    credits = _credits(brief, input_data.get("rights_report") or [])
    main_preset = brief.get("render_preset") or "youtube_16x9"
    graphics: Dict[str, List[Dict[str, Any]]] = {}
    notes: List[str] = []
    manual: List[str] = []

    for kind, preset_name in KIND_PRESETS.items():
        cut = edit.get(kind) or {}
        v1 = (cut.get("tracks") or {}).get("V1") or []
        if not v1:
            continue
        preset = get_preset(preset_name or main_preset)
        w, h = preset.width, preset.height
        total = sum(float(e["out"]) - float(e["in"]) for e in v1)
        folder = os.path.join(out_dir, kind)
        items: List[Dict[str, Any]] = []

        if total >= TITLE_SECONDS + 1:
            card = cards.title_card(title, w, h, os.path.join(folder, "title.png"))
            items.append({**card, "kind": "title", "start": 0.3, "end": min(TITLE_SECONDS, total - 0.5), "fade": True})

        if kind == "main":
            for person in people:
                event = next((e for e in v1 if e.get("role") == A_ROLL and _matches(person, e, cameras)), None)
                if event is None:
                    notes.append(f"no clip of {person['name']} found (match {person.get('match')!r}): no name caption")
                    continue
                start = float(event["start"]) + 1.0
                end = min(start + LOWER_THIRD_SECONDS, float(event["start"]) + float(event["out"]) - float(event["in"]) - 0.3)
                if end - start < 2.0:
                    notes.append(f"{person['name']}'s first clip is too short for a name caption")
                    continue
                card = cards.lower_third(person["name"], str(person.get("role") or ""), w, h,
                                         os.path.join(folder, f"lower_third_{len(items):02d}.png"))
                items.append({**card, "kind": "lower_third", "start": round(start, 3), "end": round(end, 3), "fade": True,
                              "clip": event.get("file")})
            for place in locations:
                section = place.get("section")
                event = next((e for e in v1 if section is None or e.get("section") == section), None)
                if event is None:
                    notes.append(f"section {section!r} of {place['name']} is not in the edit: no place card")
                    continue
                start = max(float(event["start"]) + 0.5, TITLE_SECONDS + 0.3 if float(event["start"]) < TITLE_SECONDS else 0)
                end = min(start + LOCATION_SECONDS, total - 0.3)
                if end - start < 2.0:
                    continue
                lat, lon = place.get("lat"), place.get("lon")
                card = cards.location_card(place["name"], float(lat) if lat is not None else None,
                                           float(lon) if lon is not None else None, w, h,
                                           os.path.join(folder, f"location_{len(items):02d}.png"))
                items.append({**card, "kind": "location", "start": round(start, 3), "end": round(end, 3), "fade": True})
                manual.append(f"Fusion: for an animated map of {place['name']}, add your map template at "
                              f"{start:.1f} s (a place card is used until then).")
            if total >= END_CARD_SHORTEST_CUT:
                card = cards.end_card(title, credits, w, h, os.path.join(folder, "end_card.png"))
                if card["credits_left_out"]:
                    notes.append(f"{len(card['credits_left_out'])} credit line(s) did not fit on the end card")
                items.append({**card, "kind": "end_card", "start": round(total - END_CARD_SECONDS, 3), "end": round(total, 3),
                              "fade": True})
            elif credits:
                notes.append("the cut is too short for an end card, but licences need credits: add them in the description")
        graphics[kind] = items

    if not people:
        notes.append("add people (name, role, and a word from their clip's file or camera name) to the brief for name captions")
    return {
        "graphics": graphics,
        "notes": notes,
        "manual_steps": manual,
        "credits": credits,
        "checks": {"text_contrast_worst_case": cards.worst_contrast(), "contrast_needed": 4.5,
                   "contrast_ok": cards.worst_contrast() >= 4.5, "safe_area": "5 % margins; 9:16 also clear of top 12 %, bottom 20 %",
                   "source": "computed from the card colours (WCAG 2 formula)"},
    }
