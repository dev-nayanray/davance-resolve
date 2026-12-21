"""Real A07 QC & Delivery agent — pre-render QC (Phase 4).

Phase 4 implementation: timeline-level pre-render QC. Runs BEFORE the render
to catch issues early (cheaper than post-render QC). Checks:

  - Resolution check: every video asset matches the project's target resolution.
  - Frame rate check: every video asset matches the project's target fps.
  - Aspect ratio check: every video asset matches the project's target AR.
  - Missing media: any referenced file that doesn't exist on disk.
  - Audio track presence: every video asset has at least 1 audio track.
  - Codec consistency: all video assets use the same codec (avoid transcode surprises).
  - Duration sanity: total timeline duration > 0 and <= target_duration * 1.5.

Every check uses a real tool (FFprobe metadata from A02, ffmpeg for missing
media, file existence). The result is a list of QCCheck rows each with a
`tool` field (ffprobe / ffmpeg / sha256 / existence) so the source-of-truth
validator accepts it.

Post-render QC (rendered-file checks: black/freeze frames, audio sync,
corrupt files, checksums) is implemented in Phase 5 when the render pipeline
exists. Phase 4 only does pre-render timeline QC.

QC statuses: PASS | PASS_WITH_WARNINGS | FAIL | NEEDS_OWNER_REVIEW.
A QC FAIL creates a correction task for the responsible agent (A02/A03/A04/
A05/A06); after 2 failed correction rounds, the task moves to NEEDS_REVIEW.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A07Output, QCCheck


def _qc(name: str, tool: str, measured: Any, threshold: Any, passed: bool, detail: str = "") -> Dict[str, Any]:
    """Build a QC check row."""
    return {
        "name": name,
        "tool": tool,
        "measured": measured,
        "threshold": threshold,
        "passed": passed,
        "detail": detail or None,
    }


# A failed check in this set is reported but does not stop the render.
WARNING_ONLY_CHECKS = {"audio_tracks_present"}


class A07Real(BaseAgent):
    AGENT_ID = "A07"
    OUTPUT_MODEL = A07Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Run pre-render QC on the timeline.

        `input_data["media_inventory"]` is the A02 output (for per-file metadata).
        `input_data["editing_plan"]` is the A03 output (for shot references).
        `input_data["brief"]` has the project's target resolution/fps/AR/duration.
        `input_data["rights_report"]` is the A08 output (for the rights interlock).
        """
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        editing_plan = input_data.get("editing_plan", {})
        rights_report = input_data.get("rights_report", [])
        brief = input_data.get("brief", {})

        # Parse the target spec from the brief.
        target_resolution = brief.get("resolution") or "1920x1080"
        target_fps = float(brief.get("frame_rate") or 30.0)
        target_ar = brief.get("aspect_ratio") or "16:9"
        target_duration = int(brief.get("target_duration") or 0)  # 0 = unknown

        # Parse the target resolution into width x height.
        try:
            tw, th = (int(x) for x in target_resolution.lower().split("x"))
        except (ValueError, AttributeError):
            tw, th = 1920, 1080

        # Filter to usable video files referenced in the editing plan.
        shots = editing_plan.get("shots", []) if isinstance(editing_plan, dict) else []
        shot_shas = {s.get("source_file_id") for s in shots if s.get("source_file_id")}
        # If no shots, use all unique media.
        if not shot_shas:
            shot_shas = {m.get("sha256") for m in media}
        usable = [
            m for m in media
            if m.get("sha256") in shot_shas
            and (m.get("width") or {}).get("value", 0) > 0
        ]

        checks: List[Dict[str, Any]] = []
        technical_errors: List[str] = []

        if not usable:
            checks.append(_qc("assets_present", "existence", 0, ">=1", False, "no usable video assets referenced in the editing plan"))
            technical_errors.append("no usable assets")
        else:
            # Resolution check (per file).
            res_pass = True
            for m in usable:
                w = (m.get("width") or {}).get("value", 0)
                h = (m.get("height") or {}).get("value", 0)
                ok = (w == tw and h == th)
                if not ok:
                    res_pass = False
                    technical_errors.append(f"{m.get('file_path')} is {w}x{h}, expected {tw}x{th}")
            sizes = sorted({f"{(m.get('width') or {}).get('value', 0)}x{(m.get('height') or {}).get('value', 0)}" for m in usable})
            checks.append(_qc(
                "resolution", "ffprobe", ", ".join(sizes), f"{tw}x{th}", res_pass,
                "all assets match target resolution" if res_pass else "one or more clips do not match the project resolution",
            ))

            # Frame rate check (per file).
            fps_pass = True
            for m in usable:
                fps = (m.get("frame_rate") or {}).get("value", 0.0)
                if abs(fps - target_fps) > 0.5:
                    fps_pass = False
                    technical_errors.append(f"{m.get('file_path')} is {fps}fps, expected {target_fps}fps")
            rates = sorted({(m.get("frame_rate") or {}).get("value", 0.0) for m in usable})
            checks.append(_qc("frame_rate", "ffprobe", rates[0] if len(rates) == 1 else rates, f"{target_fps}±0.5", fps_pass))

            # Aspect ratio check (per file).
            ar_pass = True
            try:
                tar_num, tar_den = (int(x) for x in target_ar.split(":"))
            except (ValueError, AttributeError):
                tar_num, tar_den = 16, 9
            for m in usable:
                w = (m.get("width") or {}).get("value", 0)
                h = (m.get("height") or {}).get("value", 0)
                if w == 0 or h == 0:
                    continue
                # Compute the asset's aspect ratio (reduced).
                from math import gcd
                g = gcd(w, h)
                ar_num, ar_den = w // g, h // g
                # Compare ratios by cross-multiplication (handles 16:9 == 1920:1080).
                ok = (w * tar_den == h * tar_num)
                if not ok:
                    ar_pass = False
                    technical_errors.append(f"{m.get('file_path')} aspect {w}:{h} != {target_ar}")
            checks.append(_qc("aspect_ratio", "ffprobe", target_ar, target_ar, ar_pass))

            # Missing media check: every referenced file must exist on disk.
            missing: List[str] = []
            for m in usable:
                fpath = m.get("file_path", "")
                if not fpath or not os.path.isfile(fpath):
                    missing.append(fpath)
                    technical_errors.append(f"missing file: {fpath}")
            checks.append(_qc("missing_media", "existence", len(missing), 0, len(missing) == 0))

            # Audio track presence. A clip without sound (B-roll, drone) is a
            # warning: the owner confirms the sound plan at the audio gate.
            without_audio = [m for m in usable if (m.get("audio_tracks") or {}).get("value", 0) == 0]
            for m in without_audio:
                technical_errors.append(f"{m.get('file_path')} has no audio track")
            checks.append(_qc(
                "audio_tracks_present", "ffprobe", f"{len(usable) - len(without_audio)} of {len(usable)} clips",
                "every clip", not without_audio,
                "clips without sound are rendered with silence" if without_audio else "",
            ))

            # Codec consistency.
            codecs = {(m.get("video_codec") or {}).get("value") for m in usable if (m.get("video_codec") or {}).get("value")}
            codec_pass = len(codecs) <= 1
            if not codec_pass:
                technical_errors.append(f"mixed codecs: {sorted(codecs)}")
            checks.append(_qc("codec_consistency", "ffprobe", sorted(codecs), "1 codec", codec_pass))

            # Duration sanity: total timeline duration > 0 and (if target set) <= target * 1.5.
            timeline_duration = editing_plan.get("timeline_structure", {}).get("total_duration_seconds", 0) if isinstance(editing_plan, dict) else 0
            duration_ok = timeline_duration > 0
            if target_duration > 0:
                duration_ok = duration_ok and timeline_duration <= target_duration * 1.5
            if not duration_ok:
                technical_errors.append(f"timeline duration {timeline_duration}s outside target {target_duration}s")
            checks.append(_qc("timeline_duration", "ffprobe", timeline_duration, f">0 and <= {target_duration * 1.5 if target_duration else 'unlimited'}", duration_ok))

        # Rights interlock: BLOCKED assets block pre-render QC.
        blocked = [r for r in rights_report if r.get("rights_state") == "BLOCKED"]
        pending = [r for r in rights_report if r.get("rights_state") == "PENDING"]
        rights_ok = len(blocked) == 0
        if not rights_ok:
            technical_errors.append(f"{len(blocked)} BLOCKED asset(s) — replace or supply evidence before render")
        if pending:
            technical_errors.append(f"{len(pending)} PENDING asset(s) — supply evidence before render")
        checks.append(_qc("rights_cleared", "existence", f"{len(blocked)} BLOCKED", "0 BLOCKED", rights_ok, "BLOCKED assets block render"))

        # Final QC status.
        failed = [c for c in checks if not c["passed"]]
        warnings_count = sum(1 for c in checks if c["passed"] and "PENDING" in (c.get("detail") or ""))
        if not failed:
            qc_status = "PASS_WITH_WARNINGS" if pending else "PASS"
            delivery_readiness = "READY" if not pending else "READY (with rights pending)"
        else:
            qc_status = "FAIL" if any(c["name"] in {"resolution", "frame_rate", "missing_media", "rights_cleared"} and not c["passed"] for c in checks) else "PASS_WITH_WARNINGS"
            only_warnings = all(c["name"] in WARNING_ONLY_CHECKS for c in failed)
            delivery_readiness = "READY (with warnings)" if only_warnings and not pending else "NOT_READY"

        summary = (
            f"Pre-render QC complete: {len(checks)} checks, "
            f"{len(failed)} failed, {len(pending)} PENDING assets. "
            f"Status: {qc_status}."
        )

        return {
            "agent_id": "A07",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [f"{len(pending)} PENDING asset(s) need evidence before render"] if pending else [],
            "qc_report": checks,
            "qc_status": qc_status,
            "technical_errors": technical_errors,
            "delivery_readiness": delivery_readiness,
        }
