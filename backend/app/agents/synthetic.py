"""11 synthetic agents for Phase 2.

Each agent produces a deterministic, schema-valid output. The purpose is to
exercise the workflow engine, the validators, the approval gates, the
SUPERSEDED cascade, and the dashboard — WITHOUT requiring Resolve, FFmpeg,
Whisper, or a real LLM. Phase 3 replaces these with real implementations.

The synthetic outputs include realistic structure:
  - Measured fields (duration, sha256, loudness) carry a `source` provenance
    from a deterministic tool, satisfying the source-of-truth validator.
  - Creative fields (summary, suggestions) are allowed `source='unknown'.
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List

from app.agents.base import AgentRunResult, BaseAgent
from app.agents.schemas import (
    A01Output,
    A02Output,
    A03Output,
    A04Output,
    A05Output,
    A06Output,
    A07Output,
    A08Output,
    A09Output,
    A10Output,
    A11Output,
    AssetRights,
    MediaItem,
    PlatformPackage,
    QCCheck,
    ShotRef,
    SourcedValue,
    ThumbnailVariation,
)


def _sv(value: Any, source: str, detail: str = "") -> Dict[str, Any]:
    """Build a SourcedValue dict."""
    return {"value": value, "source": source, "detail": detail or None}


class A01Synthetic(BaseAgent):
    AGENT_ID = "A01"
    USES_AI = True
    OUTPUT_MODEL = A01Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        brief = input_data.get("brief", {})
        plan = None
        if input_data.get("stage_name", "PROJECT_INTAKE") == "PROJECT_INTAKE":
            from app.planning.production import build_plan

            # Agent 1's production plan, from the brief and the research the owner approved.
            plan = build_plan(brief, input_data.get("research"))
        # Phase L: use the LLM for the project brief + status summary.
        try:
            from app.ai.client import get_llm
            llm = get_llm()
            result = llm.structured(
                system_prompt=(
                    "You are the Main Orchestrator. You write the project brief "
                    "and the status summary. You NEVER decide workflow state — the "
                    "Python state machine does. You summarize progress for the owner "
                    "and draft approval requests."
                ),
                user_prompt=f"Project: {brief.get('name', 'project')}\nType: {brief.get('type', 'youtube_essay')}",
                output_model=A01Output,
                facts=brief,
            )
            if result.ok and result.output:
                answer = result.output.model_dump()
                # The plan stays the rule-built one: an AI may not add facts the owner did not approve.
                answer["production_plan"] = plan
                if plan:
                    answer["warnings"] = list(answer.get("warnings") or []) + plan["warnings"]
                return answer
        except Exception:
            pass  # fall through to the deterministic fallback
        return {
            "agent_id": "A01",
            "schema_version": "0.1.0",
            "summary": f"Project intake complete for '{brief.get('name', 'project')}'."
                       + (f" Production plan: {len(plan['script']['sections'])} sections, {len(plan['storyboard'])} storyboard panels." if plan else ""),
            "warnings": list(plan["warnings"]) if plan else [],
            "production_plan": plan,
            "project_brief": brief,
            "status_summary": "Project created. Ready for media intake.",
            "approval_request": None,
            "final_report": None,
        }


class A02Synthetic(BaseAgent):
    AGENT_ID = "A02"
    OUTPUT_MODEL = A02Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        files = input_data.get("files", [])
        items: List[Dict[str, Any]] = []
        for f in files:
            path = f.get("file_path", "sample.mp4")
            sha = f.get("sha256") or hashlib.sha256(path.encode()).hexdigest()
            items.append(
                {
                    "file_path": path,
                    "sha256": sha,
                    "duration_seconds": _sv(60.0, "ffprobe", "synthetic"),
                    "width": _sv(1920, "ffprobe"),
                    "height": _sv(1080, "ffprobe"),
                    "frame_rate": _sv(30.0, "ffprobe"),
                    "audio_tracks": _sv(1, "ffprobe"),
                    "mime": _sv("video/mp4", "ffprobe"),
                    "duplicate_of": None,
                    "scene_cuts": _sv([0.0, 15.0, 30.0, 45.0], "pyscenedetect"),
                    "best_shot_score": 0.8,
                }
            )
        return {
            "agent_id": "A02",
            "schema_version": "0.1.0",
            "summary": f"Analyzed {len(items)} media file(s).",
            "warnings": [],
            "media_inventory": items,
            "footage_summary": "Synthetic footage analysis: 3 scenes detected per clip.",
            "recommended_editing_sections": [
                {"label": "opening", "start": 0.0, "end": 15.0},
                {"label": "main", "start": 15.0, "end": 45.0},
                {"label": "closing", "start": 45.0, "end": 60.0},
            ],
        }


class A03Synthetic(BaseAgent):
    AGENT_ID = "A03"
    OUTPUT_MODEL = A03Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        media = input_data.get("media_inventory", [])
        shots: List[Dict[str, Any]] = []
        for i, m in enumerate(media[:5]):
            shots.append(
                {
                    "shot_id": f"shot_{i+1}",
                    "source_file_id": m.get("sha256", ""),
                    "in_point_seconds": 0.0,
                    "out_point_seconds": 15.0,
                    "role": "A-roll" if i == 0 else "B-roll",
                }
            )
        return {
            "agent_id": "A03",
            "schema_version": "0.1.0",
            "summary": "Editing blueprint produced from footage analysis.",
            "warnings": [],
            "editing_blueprint": {"structure": "hook → main → conclusion", "target_duration": 180},
            "shots": shots,
            "timeline_structure": {"tracks": ["V1", "A1", "A2"], "clip_count": len(shots)},
            "scene_timing": {"opening": 15, "main": 120, "closing": 45},
        }


class A04Synthetic(BaseAgent):
    AGENT_ID = "A04"
    OUTPUT_MODEL = A04Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "agent_id": "A04",
            "schema_version": "0.1.0",
            "summary": "Color correction plan produced.",
            "warnings": [],
            "color_correction_plan": {"exposure": "+0.2", "white_balance": "auto", "contrast": "1.1"},
            "lut_suggestions": [{"name": "Rec709", "source": "built-in"}],
            "shot_matching_report": {"matches": 5, "mismatches": 0},
            "highlight_shadow_analysis": {"highlights": "ok", "shadows": "ok"},
        }


class A05Synthetic(BaseAgent):
    AGENT_ID = "A05"
    OUTPUT_MODEL = A05Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "agent_id": "A05",
            "schema_version": "0.1.0",
            "summary": "Fusion & motion graphics plan produced.",
            "warnings": [],
            "fusion_workflow": {"title_node": "Title01", "lower_third": "LT01"},
            "motion_graphics_plan": {"intro": 5, "outro": 5},
            "title_design": {"text": "Project Title", "font": "Inter", "size": 72},
            "template_recommendations": [{"template_id": "intro_01", "verified": True}],
        }


class A06Synthetic(BaseAgent):
    AGENT_ID = "A06"
    OUTPUT_MODEL = A06Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "agent_id": "A06",
            "schema_version": "0.1.0",
            "summary": "Audio mix plan produced.",
            "warnings": [],
            "audio_editing_plan": {"dialogue_gain": "0dB", "music_gain": "-12dB"},
            "sound_design_blueprint": {"ambient": "room_tone", "sfx_count": 3},
            "music_placement": [{"track": "bg_music", "in": 0.0, "out": 180.0}],
            "sfx_list": [{"name": "whoosh", "at": 2.0}],
            "audio_qc": {"status": "PASS"},
            "loudness_lufs": _sv(-16.0, "pyloudnorm", "EBU R128 integrated"),
            "true_peak_dbtp": _sv(-1.5, "pyloudnorm"),
        }


class A07Synthetic(BaseAgent):
    AGENT_ID = "A07"
    OUTPUT_MODEL = A07Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        checks: List[Dict[str, Any]] = [
            {"name": "resolution", "tool": "ffprobe", "measured": "1920x1080", "threshold": "1920x1080", "passed": True},
            {"name": "frame_rate", "tool": "ffprobe", "measured": 30.0, "threshold": 30.0, "passed": True},
            {"name": "aspect_ratio", "tool": "ffprobe", "measured": "16:9", "threshold": "16:9", "passed": True},
            {"name": "audio_sync", "tool": "ffmpeg", "measured": 0, "threshold": 1, "passed": True},
            {"name": "black_frames", "tool": "ffmpeg", "measured": 0, "threshold": 0, "passed": True},
            {"name": "freeze_frames", "tool": "ffmpeg", "measured": 0, "threshold": 0, "passed": True},
            {"name": "loudness_lufs", "tool": "pyloudnorm", "measured": -16.0, "threshold": "-23..-14", "passed": True},
            {"name": "true_peak_dbtp", "tool": "pyloudnorm", "measured": -1.5, "threshold": -1.0, "passed": True},
            {"name": "corrupt_file", "tool": "ffmpeg", "measured": False, "threshold": False, "passed": True},
            {"name": "render_complete", "tool": "ffmpeg", "measured": True, "threshold": True, "passed": True},
            {"name": "checksum_sha256", "tool": "sha256", "measured": "abc123...", "threshold": "abc123...", "passed": True},
        ]
        return {
            "agent_id": "A07",
            "schema_version": "0.1.0",
            "summary": "QC complete.",
            "warnings": [],
            "qc_report": checks,
            "qc_status": "PASS",
            "technical_errors": [],
            "delivery_readiness": "READY",
        }


class A08Synthetic(BaseAgent):
    AGENT_ID = "A08"
    OUTPUT_MODEL = A08Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        assets = input_data.get("assets", [])
        report: List[Dict[str, Any]] = []
        for a in assets:
            report.append(
                {
                    "asset_ref": a.get("asset_ref", ""),
                    "rights_state": a.get("rights_state", "CLEARED"),
                    "license_type": "CC-BY-4.0",
                    "evidence_pointer": "12_License_Evidence/cc-by.txt",
                    "attribution_required": True,
                    "risk_note": None,
                }
            )
        return {
            "agent_id": "A08",
            "schema_version": "0.1.0",
            "summary": "Rights review complete.",
            "warnings": [],
            "rights_report": report,
            "attribution_list": ["Music: Artist (CC-BY)"],
            "copyright_risk_status": "LOW",
        }


class A09Synthetic(BaseAgent):
    AGENT_ID = "A09"
    OUTPUT_MODEL = A09Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        thumbnails: List[Dict[str, Any]] = [
            {
                "variation_id": f"thumb_{i+1}",
                "file_path": f"10_Thumbnails/v{i+1}.jpg",
                "concept": f"Variation {i+1}: bold text + key frame",
                "text_options": [f"Option {i+1}A", f"Option {i+1}B"],
                "palette": ["#FF0000", "#FFFFFF", "#000000"],
                "aspect_ratio": "16:9",
            }
            for i in range(3)
        ]
        return {
            "agent_id": "A09",
            "schema_version": "0.1.0",
            "summary": "Produced 3 thumbnail variations.",
            "warnings": [],
            "thumbnails": thumbnails,
            "review_report": {"recommended": 0, "reason": "highest CTR potential"},
        }


class A10Synthetic(BaseAgent):
    AGENT_ID = "A10"
    OUTPUT_MODEL = A10Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "agent_id": "A10",
            "schema_version": "0.1.0",
            "summary": "SEO package produced.",
            "warnings": [],
            "titles": ["How to Edit Videos Like a Pro (2026)", "Pro Video Editing in 3 Steps"],
            "description": "In this video we cover the complete pro video editing workflow...",
            "keywords": [
                {"keyword": "video editing", "search_volume": _sv(12000, "web_lookup", "keyword tool (estimated)"), "intent": "informational"},
                {"keyword": "davinci resolve", "search_volume": _sv(9000, "web_lookup", "keyword tool (estimated)"), "intent": "informational"},
            ],
            "tags": ["video editing", "davinci resolve", "tutorial"],
            "hashtags": ["#videoediting", "#davinciresolve"],
            "chapters": [
                {"title": "Intro", "start_seconds": 0, "end_seconds": 15},
                {"title": "Main", "start_seconds": 15, "end_seconds": 165},
                {"title": "Outro", "start_seconds": 165, "end_seconds": 180},
            ],
            "metadata_package": {"language": "en", "category": "Education"},
        }


class A11Synthetic(BaseAgent):
    AGENT_ID = "A11"
    OUTPUT_MODEL = A11Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        packages: List[Dict[str, Any]] = [
            {
                "platform": "youtube",
                "title": "How to Edit Videos Like a Pro (2026)",
                "description": "In this video we cover the complete pro video editing workflow...",
                "tags": ["video editing", "davinci resolve", "tutorial"],
                "hashtags": ["#videoediting"],
                "category": "Education",
                "thumbnail_ref": "10_Thumbnails/v1.jpg",
                "video_file_ref": "09_Exports/project_v01_youtube_16x9.mp4",
            },
            {
                "platform": "facebook",
                "title": "How to Edit Videos Like a Pro",
                "description": "Complete pro video editing workflow...",
                "tags": ["video editing"],
                "hashtags": ["#videoediting"],
                "category": None,
                "thumbnail_ref": "10_Thumbnails/v2.jpg",
                "video_file_ref": "09_Exports/project_v01_youtube_16x9.mp4",
            },
            {
                "platform": "instagram",
                "title": "Pro Video Editing in 3 Steps",
                "description": "Complete pro video editing workflow...",
                "tags": ["video editing", "tutorial"],
                "hashtags": ["#videoediting", "#tutorial"],
                "category": None,
                "thumbnail_ref": "10_Thumbnails/v3.jpg",
                "video_file_ref": "09_Exports/project_v01_shorts_9x16.mp4",
            },
        ]
        return {
            "agent_id": "A11",
            "schema_version": "0.1.0",
            "summary": "Platform publishing packages prepared.",
            "warnings": [],
            "platform_packages": packages,
            "manual_delivery_path": "11_SEO_Package/manual_delivery.zip",
            "publishing_checklist": {"youtube": True, "facebook": True, "instagram": True},
        }


# Registry: agent_id → BaseAgent instance.
# Phase 3: A02, A03, A08 use real implementations (Media Engine + deterministic
# rules). A01, A04–A07, A09–A11 still use synthetic stubs (replaced in later
# phases). The registry is the single switch: when a real agent is ready,
# we replace the synthetic entry here and the worker picks it up automatically.
# Phase 4: A04, A05, A06, A07 use real implementations (color/audio/QC
# analysis with measurable sources). A01, A09, A10, A11 still synthetic.
# Phase 6: A09, A10, A11 use real implementations (thumbnails, SEO, social).
# Only A01 (Main Orchestrator) remains synthetic — it's a coordinator, not
# a producer; Phase 7 may add an LLM to it.
from app.agents.a02_real import A02Real
from app.agents.a03_real import A03Real
from app.agents.a04_real import A04Real
from app.agents.a05_real import A05Real
from app.agents.a06_real import A06Real
from app.agents.a07_real import A07Real
from app.agents.a08_real import A08Real
from app.agents.a09_real import A09Real
from app.agents.a10_real import A10Real
from app.agents.a11_real import A11Real
from app.agents.photo_agents import (
    A13PhotoIntake,
    A14PhotoRetouch,
    A15PhotoColor,
    A16PhotoComposite,
    A17PhotoDesign,
    A18PhotoQC,
)

SYNTHETIC_AGENTS = {
    "A01": A01Synthetic(),  # coordinator; Phase 7 may add an LLM
    "A02": A02Real(),  # Phase 3: real (Media Engine)
    "A03": A03Real(),  # Phase 3: real (deterministic blueprint)
    "A04": A04Real(),  # Phase 4: real (FFmpeg + numpy color analysis)
    "A05": A05Real(),  # Phase 4: real (deterministic Fusion plan + template allow-list)
    "A06": A06Real(),  # Phase 4: real (librosa + pyloudnorm)
    "A07": A07Real(),  # Phase 4: real (pre-render QC with FFprobe)
    "A08": A08Real(),  # Phase 3: real (rights rules)
    "A09": A09Real(),  # Phase 6: real (image gen + Pillow, 3 thumbnails)
    "A10": A10Real(),  # Phase 6: real (SEO package, source-cited keywords)
    "A11": A11Real(),  # Phase 6: real (platform packages + manual delivery)
    "A13": A13PhotoIntake(),  # Phase 10: photo intake, metadata, measurements, plan
    "A14": A14PhotoRetouch(),  # Phase 10: natural portrait retouching
    "A15": A15PhotoColor(),  # Phase 10: RAW, exposure, white balance, looks
    "A16": A16PhotoComposite(),  # Phase 10: masks, backgrounds, Fusion layers
    "A17": A17PhotoDesign(),  # Phase 10: formats and text designs
    "A18": A18PhotoQC(),  # Phase 10: photo QC on the exported files
}


def get_agent(agent_id: str) -> BaseAgent:
    """Return the agent instance for the given ID."""
    if agent_id not in SYNTHETIC_AGENTS:
        raise KeyError(f"unknown agent {agent_id}")
    return SYNTHETIC_AGENTS[agent_id]
