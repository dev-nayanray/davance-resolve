"""Turn the approved colour, motion-graphics and audio plans into Resolve commands.

Run before the render job is added, so what Resolve renders is what the owner
approved. Each command is safe to repeat (the controller checks what is
already there), and is sent with its own idempotency key.

What cannot be done automatically is returned as a manual step, in words the
owner can follow in Resolve. The controller adds to that list any feature
whose probe check did not pass on the workstation.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.media.luts import scan_folder

# Resolve's default length for a Fusion title is 5 seconds; a shorter edit would grow.
TITLE_SECONDS = 5.0


@dataclass
class ConformStep:
    name: str      # stable, used in the idempotency key
    command: str
    payload: Dict[str, Any]


@dataclass
class ConformPlan:
    steps: List[ConformStep] = field(default_factory=list)
    manual_steps: List[str] = field(default_factory=list)


def _cdl(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {key: entry[key] for key in ("slope", "offset", "power", "saturation") if key in entry}


def _edit_seconds(input_data: Dict[str, Any]) -> float:
    shots = (input_data.get("editing_plan") or {}).get("shots") or []
    total = 0.0
    for shot in shots:
        try:
            total += float(shot["out_point_seconds"]) - float(shot["in_point_seconds"])
        except (KeyError, TypeError, ValueError):
            continue
    return total


def _colour(input_data: Dict[str, Any], lut_folder: Optional[str], plan: ConformPlan) -> None:
    colour = (input_data.get("color_plan") or {}).get("color_correction_plan") or {}
    per_shot = {p.get("shot_ref"): p for p in colour.get("per_shot") or [] if isinstance(p, dict)}
    if not per_shot:
        return
    lut_files = {
        f["name"].lower(): f["file"]
        for f in scan_folder(lut_folder).get("files", []) if f.get("ok")
    }
    used = {s.get("source_file_id") for s in (input_data.get("editing_plan") or {}).get("shots") or [] if isinstance(s, dict)}
    nodes_by_shot = {row.get("source_file_id"): row.get("nodes") or [] for row in (colour.get("grade") or {}).get("clips") or []}
    grades = []
    for entry in colour.get("cdl") or []:
        shot = per_shot.get(entry.get("shot_ref"))
        if not shot or not shot.get("file_path"):
            continue
        if used and entry.get("shot_ref") not in used:
            continue  # analysed but not in the edit: nothing on the timeline to grade
        grade: Dict[str, Any] = {"source_path": shot["file_path"], "cdl": _cdl(entry)}
        lut_name = (shot.get("camera_profile") or {}).get("conversion_lut")
        if lut_name:
            lut_file = lut_files.get(str(lut_name).lower())
            if lut_file:
                grade["lut_path"] = lut_file
            else:
                plan.manual_steps.append(
                    f"Color page: apply the conversion LUT '{lut_name}' to the clips from "
                    f"{os.path.basename(shot['file_path'])} (no {lut_name}.cube in the LUT folder)."
                )
        _look_nodes(grade, nodes_by_shot.get(entry.get("shot_ref")) or [], lut_files, plan)
        grades.append(grade)
    if grades:
        plan.steps.append(ConformStep("grade", "apply_grade", {"grades": grades}))


def _look_nodes(grade: Dict[str, Any], nodes: List[Dict[str, Any]], lut_files: Dict[str, str], plan: ConformPlan) -> None:
    """Agent 6's look (node 2, a CDL) and creative LUT (node 3). Node 1 is the correction above."""
    extra = []
    for node in nodes:
        index = int(node.get("index") or 0)
        if index < 2:
            continue
        if node.get("cdl"):
            extra.append({"index": index, "name": node.get("name"), "cdl": _cdl(node["cdl"])})
        elif node.get("lut"):
            name = str(node["lut"])
            lut_file = lut_files.get(name.lower()) or lut_files.get(name.lower().removesuffix(".cube"))
            if lut_file:
                extra.append({"index": index, "name": node.get("name"), "lut_path": lut_file})
            else:
                step = (f"Color page: add the creative LUT '{name}' on node {index} "
                        f"(no {name.removesuffix('.cube')}.cube in the LUT folder).")
                if step not in plan.manual_steps:
                    plan.manual_steps.append(step)
    if extra:
        grade["nodes"] = extra


def _titles(input_data: Dict[str, Any], project_name: str, plan: ConformPlan) -> None:
    fusion = input_data.get("fusion_plan") or {}
    if not fusion:
        return
    text = str((fusion.get("title_design") or {}).get("text") or project_name)
    if _edit_seconds(input_data) >= TITLE_SECONDS + 1:
        plan.steps.append(ConformStep("title", "insert_title", {"title_name": "Text+", "text": text, "record_frame": 0}))
    else:
        plan.manual_steps.append(
            f"Edit page: the edit is shorter than a {TITLE_SECONDS:g}-second title; add the title '{text}' by hand "
            "and trim it to the edit."
        )
    graphics = fusion.get("motion_graphics_plan") or {}
    drawn = bool((fusion.get("graphics") or {}).get("main"))
    for third in [] if drawn else graphics.get("lower_thirds") or []:
        if isinstance(third, dict):
            plan.manual_steps.append(
                f"Edit page: add the lower third '{third.get('template')}' at {third.get('at_seconds')} s "
                "(Fusion templates are not inserted automatically yet)."
            )
    outro = graphics.get("outro") or {}
    if outro.get("template") and not drawn:
        plan.manual_steps.append(f"Edit page: add the end card '{outro['template']}' over the last seconds.")


def _graphics(input_data: Dict[str, Any], kind: str, plan: ConformPlan) -> None:
    """Agent 9's drawn graphics (name captions, place cards, end card) on a track above the picture.

    The title stays a Text+ title (editable in Resolve), so its drawn copy is not placed.
    """
    fusion = input_data.get("fusion_plan") or {}
    items = [
        {"path": g["png"], "record_seconds": g["start"], "seconds": round(float(g["end"]) - float(g["start"]), 3),
         "kind": g.get("kind")}
        for g in (fusion.get("graphics") or {}).get(kind) or []
        if isinstance(g, dict) and g.get("png") and g.get("kind") != "title" and os.path.isfile(g["png"])
    ]
    if items:
        plan.steps.append(ConformStep("graphics", "place_graphics", {"graphics": items}))
    for step in fusion.get("manual_steps") or []:
        if kind == "main" and step not in plan.manual_steps:
            plan.manual_steps.append(step)


def _subtitles(input_data: Dict[str, Any], kind: str, plan: ConformPlan) -> None:
    entry = ((input_data.get("audio_plan") or {}).get("subtitles") or {}).get(kind) or {}
    srt = ((entry.get("files") or {}).get("original") or {}).get("srt")
    if srt:
        plan.manual_steps.append(
            f"Edit page: File > Import > Subtitle, choose {os.path.basename(srt)} (in 06_AI_Assets/subtitles) and drag it "
            "to the start of the subtitle track (Resolve's scripting cannot place subtitles)."
        )


def _mix(input_data: Dict[str, Any], kind: str, plan: ConformPlan) -> bool:
    """The finished stems of this cut; True when they replace the per-clip cleaned audio."""
    mix = ((input_data.get("audio_plan") or {}).get("mixes") or {}).get(kind) or {}
    stems = [
        {"path": path, "record_seconds": 0.0, "seconds": mix.get("seconds"), "stem": name}
        for name, path in (mix.get("stems") or {}).items()
        if path and os.path.isfile(path) and mix.get("seconds")
    ]
    if len(stems) == 3:
        plan.steps.append(ConformStep("mix", "place_mix", {"stems": stems}))
        return True
    return False


def _audio(input_data: Dict[str, Any], plan: ConformPlan, kind: str = "main") -> None:
    audio = input_data.get("audio_plan") or {}
    editing = audio.get("audio_editing_plan") or {}
    if _mix(input_data, kind, plan):
        placements = []
    else:
        placements = None
    if placements is None:
        placements = [
            {"source_path": item["source_path"], "cleaned_path": item["processed_path"]}
            for item in editing.get("processed_audio_files") or []
            if isinstance(item, dict) and item.get("source_path") and item.get("processed_path")
        ]
    if placements:
        plan.steps.append(ConformStep("audio", "place_audio", {"placements": placements}))
    markers = [m for m in (audio.get("sound_design_blueprint") or {}).get("timeline_markers") or [] if isinstance(m, dict)]
    by_frame: Dict[int, List[Dict[str, Any]]] = {}
    for marker in markers:
        by_frame.setdefault(int(marker.get("frame") or 0), []).append(marker)
    merged = []
    for frame, group in sorted(by_frame.items()):
        # Resolve keeps one marker per frame: notes for the same frame are joined.
        name = group[0].get("name") if len(group) == 1 else f"Audio Mix ({len(group)} sources)"
        note = "\n".join(f"{m.get('name')}: {m.get('note')}" for m in group) if len(group) > 1 else group[0].get("note")
        merged.append({"frame": frame, "color": group[0].get("color") or "Blue", "name": name, "note": note or "",
                       "duration": 1, "custom_data": f"davance:audio:{frame}"})
    if merged:
        plan.steps.append(ConformStep("markers", "add_markers", {"markers": merged}))


def build_conform_plan(input_data: Dict[str, Any], project_name: str, lut_folder: Optional[str],
                       kind: str = "main") -> ConformPlan:
    plan = ConformPlan()
    _colour(input_data, lut_folder, plan)
    _titles(input_data, project_name, plan)
    _graphics(input_data, kind, plan)
    _audio(input_data, plan, kind)
    _subtitles(input_data, kind, plan)
    return plan
