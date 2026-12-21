"""Real A07 post-render QC agent — runs the post_render_qc suite on the file.

This is the post-render variant of A07 (workflow stage 14). It reads the
rendered file path + the preset + the expected duration, and runs the full
post-render QC suite from `app/render/post_render_qc.py`.

Every QC value comes from a deterministic tool (ffprobe / ffmpeg / pyloudnorm /
sha256 / existence) and carries a `source` provenance so the source-of-truth
validator accepts it. The LLM cannot invent QC values.

QC statuses: PASS | PASS_WITH_WARNINGS | FAIL | NEEDS_OWNER_REVIEW.
QC FAIL creates a correction task for the responsible agent (A03/A04/A05/A06
or the Resolve Controller); after 2 failed correction rounds → NEEDS_REVIEW.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from app.agents.base import BaseAgent
from app.agents.schemas import A07Output
from app.render.post_render_qc import post_render_qc


def is_silent_plan(audio_plan: Optional[Dict[str, Any]]) -> bool:
    """True when the approved A06 plan says the video is delivered without sound."""
    return bool(((audio_plan or {}).get("audio_editing_plan") or {}).get("silent"))


class A07PostRenderReal(BaseAgent):
    """The post-render variant of A07.

    The pre-render A07 (`a07_real.py`) validates the timeline metadata before
    render. This post-render A07 validates the RENDERED FILE after the render.
    Both produce an A07Output schema; the worker picks the right one based on
    the workflow stage (12 = pre-render, 14 = post-render).
    """

    AGENT_ID = "A07"
    OUTPUT_MODEL = A07Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Run post-render QC on the rendered file.

        `input_data["render_file_path"]` — the rendered file path.
        `input_data["preset_name"]` — youtube_16x9 / shorts_9x16 / master.
        `input_data["expected_duration"]` — optional target duration (seconds).
        `input_data["loudness_target_preset"]` — optional loudness target preset.
        """
        file_path = input_data.get("render_file_path", "")
        preset_name = input_data.get("preset_name", "youtube_16x9")
        expected_duration = input_data.get("expected_duration")
        loudness_target = input_data.get("loudness_target_preset") or preset_name

        if not file_path:
            return {
                "agent_id": "A07",
                "schema_version": "0.1.0",
                "summary": "Post-render QC: no render file path provided.",
                "warnings": ["no render file path — A07 post-render skipped"],
                "qc_report": [
                    {"name": "file_exists", "tool": "existence", "measured": False, "threshold": True, "passed": False, "detail": "no render file path"}
                ],
                "qc_status": "FAIL",
                "technical_errors": ["no render file path"],
                "delivery_readiness": "NOT_READY",
                "render_metadata": input_data.get("render_metadata"),
            }

        result = post_render_qc(
            file_path=file_path,
            preset_name=preset_name,
            expected_duration=expected_duration,
            loudness_target_preset=loudness_target,
            expect_silent=is_silent_plan(input_data.get("audio_plan")),
        )

        summary = (
            f"Post-render QC complete: {len(result['qc_report'])} checks, "
            f"{len(result['technical_errors'])} issue(s). Status: {result['qc_status']}."
        )

        return {
            "agent_id": "A07",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [f"{len(result['technical_errors'])} technical issue(s)"] if result["technical_errors"] else [],
            "qc_report": result["qc_report"],
            "qc_status": result["qc_status"],
            "technical_errors": result["technical_errors"],
            "delivery_readiness": result["delivery_readiness"],
            "render_metadata": result.get("render_metadata") or input_data.get("render_metadata"),
        }
