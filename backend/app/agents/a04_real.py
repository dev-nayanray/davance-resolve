"""Real A04 Color Grading agent.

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

from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A04Output
from app.media import camera as camera_profiles
from app.media import color as color_engine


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

        # Sample 1 frame per usable clip and compute color stats.
        per_shot: List[Dict[str, Any]] = []
        for m in usable:
            file_path = m.get("file_path", "")
            duration = (m.get("duration_seconds") or {}).get("value", 0) or 0.0
            # Sample at 25% into the clip (avoids fade-in / fade-out).
            sample_time = max(0.5, duration * 0.25) if duration > 2.0 else 0.5
            analysis = color_engine.analyze_color(file_path, time_seconds=sample_time)
            per_shot.append(
                {
                    "shot_ref": m.get("sha256", ""),
                    "file_path": file_path,
                    "analysis": analysis.to_sourced(),
                    # Log, HDR or Rec.709, from the file's own metadata (never guessed from brightness).
                    "camera_profile": camera_profiles.detect_file(file_path),
                }
            )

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

        summary = (
            f"Color plan produced for {len(per_shot)} shot(s). "
            f"Mean exposure spread: {spread:.1f}. "
            f"LUT recommendations: {', '.join(lut_recs) or 'none'}."
        )

        return {
            "agent_id": "A04",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [
                f"shot-matching: {mismatches} mismatch(es) detected" if mismatches > 0 else "",
                *_profile_warnings(per_shot),
            ],
            "color_correction_plan": {
                "per_shot": per_shot,
                "aggregate": {
                    "mean_luminance_spread": {"value": spread, "source": "ffmpeg", "detail": "max - min across shots"},
                    "shot_match_count": matches,
                    "shot_mismatch_count": mismatches,
                },
                "instructions": [
                    {"shot_ref": p["shot_ref"], "action": "normalize_exposure", "target_mean_luma": 128}
                    for p in per_shot
                ],
                # Task 05: CDL (Color Decision List) per shot for verified LUT/CDL application.
                # CDL values: slope (gain), offset (lift), power (gamma), saturation.
                "cdl": [
                    {
                        "shot_ref": p["shot_ref"],
                        "slope": 1.0 + (128 - (p["analysis"]["mean_luminance"]["value"] or 128)) / 128.0,
                        "offset": 0.0,
                        "power": 1.0,
                        "saturation": 1.0,
                    }
                    for p in per_shot
                ],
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
