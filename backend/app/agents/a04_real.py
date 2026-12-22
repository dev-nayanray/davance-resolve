"""Real A04 Color Grading agent: blueprint Agents 5 (technical correction) and 6 (look and nodes).

Phase 7: the correction is made per clip, grouped by camera and matched to the A-roll camera, and checked on
the frames (app/grading/grade.py); the look and its node plan come from the brief's `look` and `look_lut`.
The Phase 4 fields below are kept, so the approval page, the preview and the conform keep working.

Phase 4 implementation. Reads A02's footage analysis + A03's editing plan,
samples frames with FFmpeg + numpy/opencv, and produces a color plan:

  - Exposure analysis (mean luminance + std per shot)
  - White balance (R/G, B/G ratios)
  - Highlight/shadow distribution
  - LUT recommendations from a built-in allow-list
  - Shot-matching report (cross-shot exposure consistency)

Every measured value carries `source: "ffmpeg"` (frame analysis) so the
source-of-truth validator accepts it. LUT names are restricted to the
`KNOWN_LUTS` allow-list (the LLM cannot invent LUT names).

Phase 4: deterministic heuristic, no LLM. Phase 5+ can swap in an LLM for the
creative LUT selection while keeping the measured values from this agent.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from app.agents.base import BaseAgent
from app.agents.schemas import A04Output
from app.grading import grade as grading
from app.media import camera as camera_profiles
from app.media import color as color_engine


def _reference_camera(editing_plan: Dict[str, Any], media: List[Dict[str, Any]]) -> Optional[str]:
    """The camera that carries most A-roll seconds in the main edit: every other camera is matched to it."""
    edit = (editing_plan.get("editing_blueprint") or {}).get("edit") or {}
    cameras = {m.get("sha256"): (m.get("camera") or {}).get("camera") for m in media}
    seconds: Dict[str, float] = {}
    for event in ((edit.get("main") or {}).get("tracks") or {}).get("V1") or []:
        if str(event.get("role", "")).startswith("A-roll") or event.get("role") == "A_ROLL":
            camera = cameras.get(event.get("source_file_id")) or "unknown camera"
            seconds[camera] = seconds.get(camera, 0.0) + float(event.get("seconds") or 0.0)
    return max(seconds, key=seconds.get) if seconds else None


def _in_edit(editing_plan: Dict[str, Any]) -> Optional[set]:
    edit = (editing_plan.get("editing_blueprint") or {}).get("edit")
    if not isinstance(edit, dict):
        return None
    used = set()
    for kind in ("main", "highlight", "short"):
        for track in ((edit.get(kind) or {}).get("tracks") or {}).values():
            used |= {e.get("source_file_id") for e in track or []}
    return used


class A04Real(BaseAgent):
    AGENT_ID = "A04"
    USES_AI = True
    OUTPUT_MODEL = A04Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A04 color plan from A02/A03 outputs + frame analysis.

        `input_data["media_inventory"]` is the A02 output's media_inventory.
        `input_data["editing_plan"]` is the A03 output (for shot context).
        `input_data["brief"]["type"]` is the project type (for LUT selection).
        """
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        brief = input_data.get("brief", {})
        project_type = brief.get("type", "youtube_essay")

        # Filter to unique video files (skip duplicates + corrupt).
        usable = [
            m for m in media
            if m.get("duplicate_of") is None
            and (m.get("width") or {}).get("value", 0) > 0
            and (m.get("duration_seconds") or {}).get("value", 0) > 0
        ]

        if not usable:
            return {
                "agent_id": "A04",
                "schema_version": "0.1.0",
                "summary": "No usable footage for color grading (no unique video files).",
                "warnings": ["no usable footage — A04 skipped"],
                "color_correction_plan": {},
                "lut_suggestions": [],
                "shot_matching_report": {"matches": 0, "mismatches": 0, "reason": "no footage"},
                "highlight_shadow_analysis": {},
            }

        editing_plan = input_data.get("editing_plan") or {}
        in_edit = _in_edit(editing_plan)
        if in_edit:  # grade what the edit uses; a clip left out has nothing on a timeline to grade
            usable = [m for m in usable if m.get("sha256") in in_edit] or usable

        # Measure each clip on a few frames (the Phase 4 single-frame analysis is kept for its readers).
        per_shot: List[Dict[str, Any]] = []
        grade_inputs: List[Dict[str, Any]] = []
        for m in usable:
            file_path = m.get("file_path", "")
            duration = (m.get("duration_seconds") or {}).get("value", 0) or 0.0
            sample_time = max(0.5, duration * 0.25) if duration > 2.0 else 0.5
            analysis = color_engine.analyze_color(file_path, time_seconds=sample_time)
            profile = camera_profiles.detect_file(file_path)
            per_shot.append(
                {
                    "shot_ref": m.get("sha256", ""),
                    "file_path": file_path,
                    "analysis": analysis.to_sourced(),
                    # Log, HDR or Rec.709, from the file's own metadata (never guessed from brightness).
                    "camera_profile": profile,
                }
            )
            grade_inputs.append({
                "source_file_id": m.get("sha256", ""), "file": os.path.basename(file_path),
                "camera": (m.get("camera") or {}).get("camera") or profile.get("camera"),
                "frames": grading.rgb_frames(file_path, float(duration)),
                "log_lut": profile.get("conversion_lut") if profile.get("log") else None,
            })
        look = str(brief.get("look") or grading.DEFAULT_LOOK)
        look_lut = brief.get("look_lut") or None
        if look_lut and not color_engine.is_known_lut(str(look_lut)) and not str(look_lut).lower().endswith(".cube"):
            look_lut = None  # neither a known LUT nor a file name: not used
        grade = grading.build_grade(grade_inputs, look=look, look_lut=look_lut,
                                    reference_camera=_reference_camera(editing_plan, usable))

        # Aggregate across shots.
        analyses = [p["analysis"] for p in per_shot]
        mean_lums = [a["mean_luminance"]["value"] for a in analyses if a["mean_luminance"]["value"] is not None]
        r_g_ratios = [a["r_g_ratio"]["value"] for a in analyses if a["r_g_ratio"]["value"] is not None]
        b_g_ratios = [a["b_g_ratio"]["value"] for a in analyses if a["b_g_ratio"]["value"] is not None]

        # Use the first analysis for the LUT recommendation.
        first_analysis = color_engine.ColorAnalysis(
            mean_luminance=mean_lums[0] if mean_lums else None,
            std_luminance=None,
            r_g_ratio=r_g_ratios[0] if r_g_ratios else None,
            b_g_ratio=b_g_ratios[0] if b_g_ratios else None,
            shadow_ratio=None, mid_ratio=None, highlight_ratio=None,
        )
        # Phase L: use the LLM for the creative LUT selection; fall back to
        # the deterministic heuristic.
        lut_recs: List[str] = []
        try:
            from app.ai.client import get_llm
            from app.agents.schemas import A04Output
            llm = get_llm()
            result = llm.structured(
                system_prompt=(
                    "You are the Color Grading Agent. You recommend LUTs from the "
                    "allow-list based on the measured exposure + the project type. "
                    "You NEVER invent LUT names outside the allow-list."
                ),
                user_prompt=f"Project type: {project_type}\nMean luminance: {mean_lums[0] if mean_lums else 128}",
                output_model=A04Output,
                facts={"project_type": project_type, "mean_luminance": mean_lums[0] if mean_lums else 128},
            )
            if result.ok and result.output:
                for lut in result.output.lut_suggestions:
                    name = lut.name
                    if color_engine.is_known_lut(name):
                        lut_recs.append(name)
        except Exception:
            pass
        if not lut_recs:
            lut_recs = color_engine.recommend_lut_for_analysis(first_analysis, project_type)
        # A log-to-Rec.709 LUT only for footage the metadata shows is in that log curve.
        lut_recs = camera_profiles.filter_luts(lut_recs, [p["camera_profile"] for p in per_shot])

        # Shot-matching: compute the spread of mean luminance; if the spread
        # is small (< 20), shots match well. If > 30, they need correction.
        if len(mean_lums) >= 2:
            spread = max(mean_lums) - min(mean_lums)
            matches = sum(1 for i in range(len(mean_lums) - 1) if abs(mean_lums[i+1] - mean_lums[i]) < 15)
            mismatches = len(mean_lums) - 1 - matches
        else:
            spread = 0.0
            matches = 0
            mismatches = 0

        # Highlight/shadow analysis (aggregate).
        shadow_ratios = [a["shadow_ratio"]["value"] for a in analyses if a["shadow_ratio"]["value"] is not None]
        highlight_ratios = [a["highlight_ratio"]["value"] for a in analyses if a["highlight_ratio"]["value"] is not None]
        avg_shadow = sum(shadow_ratios) / len(shadow_ratios) if shadow_ratios else None
        avg_highlight = sum(highlight_ratios) / len(highlight_ratios) if highlight_ratios else None

        passed = sum(1 for row in grade["clips"] if row.get("qc", {}).get("passed"))
        summary = (
            f"Color plan produced for {len(per_shot)} shot(s) from {len(grade['cameras'])} camera(s); "
            f"the correction check passed on {passed}. Look: {grade['look_title']}. "
            f"Mean exposure spread: {spread:.1f}. "
            f"LUT recommendations: {', '.join(lut_recs) or 'none'}."
        )

        return {
            "agent_id": "A04",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [
                # Raw brightness differences between shots are what the correction is for; what is still off after it
                # is reported per camera below.
                *_profile_warnings(per_shot),
                *[f"{row['file']}: correction check failed: {'; '.join(row['qc']['problems'])}"
                  for row in grade["clips"] if not row.get("qc", {}).get("passed")],
                *[f"{row['file']}: {note}" for row in grade["clips"] for note in row.get("at_limit") or []],
                *[f"camera {c['camera']} is {c['difference_to_reference'] * 100:.0f} % off the A-roll camera "
                  "after correction" for c in grade["cameras"] if c.get("matched") is False],
            ],
            "color_correction_plan": {
                "per_shot": per_shot,
                "aggregate": {
                    "mean_luminance_spread": {"value": spread, "source": "ffmpeg", "detail": "max - min across shots"},
                    "shot_match_count": matches,
                    "shot_mismatch_count": mismatches,
                },
                "instructions": [
                    {"shot_ref": row["source_file_id"], "action": "technical_correction", "reasons": row.get("reasons") or []}
                    for row in grade["clips"]
                ],
                # Node 1 per shot: white balance and exposure, per channel (Agents 5).
                "cdl": [
                    {"shot_ref": row["source_file_id"], **(row["nodes"][0]["cdl"] if row["nodes"] else
                                                        {"slope": 1.0, "offset": 0.0, "power": 1.0, "saturation": 1.0})}
                    for row in grade["clips"]
                ],
                # Agents 5 and 6: cameras, per-clip nodes, the check on the frames, the look.
                "grade": grade,
                # Task 05: Grade version management — track the grade version
                # so the owner can compare versions and approve the final one.
                "grade_version": "v1",
                "grade_locked": False,  # Never lock without owner approval
            },
            "lut_suggestions": [
                {"name": name, "type": color_engine.KNOWN_LUTS[name]["type"], "purpose": color_engine.KNOWN_LUTS[name]["purpose"]}
                for name in lut_recs
            ],
            "shot_matching_report": {
                "matches": matches,
                "mismatches": mismatches,
                "spread": spread,
                "threshold": 15.0,
                "measured": "before correction",
                "cameras_after_correction": grade["cameras"],
                "reference_camera": grade["reference_camera"],
            },
            "highlight_shadow_analysis": {
                "avg_shadow_ratio": {"value": avg_shadow, "source": "ffmpeg", "detail": "pixels < 64"},
                "avg_highlight_ratio": {"value": avg_highlight, "source": "ffmpeg", "detail": "pixels > 192"},
                "balanced": bool(avg_shadow is not None and avg_highlight is not None and abs(avg_shadow - avg_highlight) < 0.2),
            },
        }


def _profile_warnings(per_shot: List[Dict[str, Any]]) -> List[str]:
    """Footage the owner should check before grading: mixed log curves, or HDR delivered as Rec.709."""
    profiles = [p["camera_profile"] for p in per_shot]
    logs = sorted({p["profile"] for p in profiles if p.get("log")})
    out = []
    if len(logs) > 1 or (logs and any(p.get("log") is False for p in profiles)):
        out.append(f"mixed picture profiles ({', '.join(logs)} and others): set the conversion per clip in Resolve")
    if any(p.get("hdr") for p in profiles):
        out.append("HDR footage: it needs an HDR-to-Rec.709 conversion, which is not in the LUT list")
    return out
