"""Per-agent output Pydantic schemas.

Each agent declares a Pydantic v2 model for its output. The framework
validates the LLM's JSON against this model before committing the output.
A validation failure moves the task to FAILED (the LLM's output was
malformed; retrying is unlikely to help, so we record the schema error).

The `source` field on measured-value wrappers enforces the "never invent
metadata / license evidence / QC values / search volumes" rule. A measured
value without a `source` is rejected by the validator.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SourcedValue(BaseModel):
    """A measured or verified value with provenance.

    `source` must be one of: ffprobe, ffmpeg, pyscenedetect, phash,
    pyloudnorm, whisper, web_lookup, human_input, unknown.
    Values with source='unknown' are allowed only for non-measured fields
    (the agent's creative judgment, descriptions, suggestions).
    """

    value: Any
    source: str = Field(description="Provenance: ffprobe|ffmpeg|pyscenedetect|phash|pyloudnorm|whisper|web_lookup|human_input|unknown")
    detail: Optional[str] = None


VALID_SOURCES = {
    "ffprobe", "ffmpeg", "pyscenedetect", "phash", "pyloudnorm",
    "whisper", "web_lookup", "human_input", "unknown",
    # Phase 4 additions: librosa (audio feature extraction), sha256 (checksums).
    "librosa", "sha256",
}

# Fields whose values MUST come from a deterministic tool (never the LLM).
# A SourcedValue with source='unknown' or 'human_input' on these fields is rejected.
HARD_MEASURED_FIELDS = {
    "duration_seconds", "width", "height", "frame_rate", "audio_channels",
    "loudness_lufs", "true_peak_dbtp", "sha256", "file_size", "codec",
    "scene_cuts", "duplicate_of", "checksum", "render_complete",
}


class _BaseAgentOutput(BaseModel):
    """Common fields on every agent output."""

    agent_id: str
    schema_version: str = "0.1.0"
    summary: str = Field(description="One-paragraph summary of what the agent did.")
    warnings: List[str] = Field(default_factory=list)
    ai_usage: Optional[Dict[str, Any]] = None  # set by the framework when an AI provider was called


# ─── A01 Main Orchestrator ─────────────────────────────────────────────────


class A01Output(_BaseAgentOutput):
    agent_id: str = "A01"
    project_brief: Optional[Dict[str, Any]] = None
    status_summary: str
    approval_request: Optional[Dict[str, Any]] = None
    final_report: Optional[Dict[str, Any]] = None
    production_plan: Optional[Dict[str, Any]] = None  # Agent 1: direction, script outline, storyboard, schedule


# ─── A02 Footage Analysis ──────────────────────────────────────────────────


class MediaItem(BaseModel):
    """A single media file's analysis entry."""

    file_path: str
    sha256: str
    duration_seconds: SourcedValue
    width: SourcedValue
    height: SourcedValue
    frame_rate: SourcedValue
    audio_tracks: SourcedValue
    mime: SourcedValue
    duplicate_of: Optional[SourcedValue] = None
    scene_cuts: Optional[SourcedValue] = None
    best_shot_score: Optional[float] = None  # 0..1, computed from `quality` (Agent 3); never invented
    camera: Optional[Dict[str, Any]] = None  # Agent 2: make, model, picture profile and technical fields, each with its source
    proxy_path: Optional[str] = None  # Agent 2: H.264 proxy in 08_Proxy_Media
    quality: Optional[Dict[str, Any]] = None  # Agent 3: measures, verdict (keep / check / reject), reasons
    near_duplicate_of: Optional[str] = None  # Agent 3: sha256 of the better clip showing the same pictures
    speech: Optional[Dict[str, Any]] = None  # Agent 3: speech in the sound (audio rule), for A-roll / B-roll


class A02Output(_BaseAgentOutput):
    agent_id: str = "A02"
    media_inventory: List[MediaItem]
    footage_summary: str
    recommended_editing_sections: List[Dict[str, Any]] = Field(default_factory=list)


# ─── A03 Editing & Storytelling ───────────────────────────────────────────


class ShotRef(BaseModel):
    shot_id: str
    source_file_id: str  # references a ProjectAsset.sha256 or file_path
    in_point_seconds: float
    out_point_seconds: float
    role: str = Field(description="A-roll | B-roll | cutaway | intro | outro")
    section: Optional[str] = None  # Agent 4: the plan section the shot belongs to
    source_file_path: Optional[str] = None


class A03Output(_BaseAgentOutput):
    agent_id: str = "A03"
    editing_blueprint: Dict[str, Any]
    shots: List[ShotRef]
    timeline_structure: Dict[str, Any]
    scene_timing: Dict[str, Any]


# ─── A04 Color Grading ─────────────────────────────────────────────────────


class A04Output(_BaseAgentOutput):
    agent_id: str = "A04"
    color_correction_plan: Dict[str, Any]
    lut_suggestions: List[Dict[str, Any]]
    shot_matching_report: Dict[str, Any]
    highlight_shadow_analysis: Dict[str, Any]


# ─── A05 Fusion & Motion Graphics ─────────────────────────────────────────


class A05Output(_BaseAgentOutput):
    agent_id: str = "A05"
    fusion_workflow: Dict[str, Any]
    motion_graphics_plan: Dict[str, Any]
    title_design: Dict[str, Any]
    template_recommendations: List[Dict[str, Any]]
    # Phase 8: graphics drawn for each cut (Agent 9).
    graphics: Dict[str, Any] = Field(default_factory=dict)
    graphics_notes: List[str] = Field(default_factory=list)
    graphics_checks: Dict[str, Any] = Field(default_factory=dict)
    manual_steps: List[str] = Field(default_factory=list)
    credits: List[str] = Field(default_factory=list)


# ─── A06 Audio & Sound Design ──────────────────────────────────────────────


class A06Output(_BaseAgentOutput):
    agent_id: str = "A06"
    audio_editing_plan: Dict[str, Any]
    sound_design_blueprint: Dict[str, Any]
    music_placement: List[Dict[str, Any]]
    sfx_list: List[Dict[str, Any]]
    audio_qc: Dict[str, Any]
    loudness_lufs: Optional[SourcedValue] = None
    true_peak_dbtp: Optional[SourcedValue] = None
    audio_level_report: Optional[List[Dict[str, Any]]] = None  # Task 05
    # Phase 8: the finished sound and subtitles of each cut (Agents 7 and 8).
    mixes: Dict[str, Any] = Field(default_factory=dict)
    subtitles: Dict[str, Any] = Field(default_factory=dict)
    transcripts: List[Dict[str, Any]] = Field(default_factory=list)
    narration: Dict[str, Any] = Field(default_factory=dict)
    sound_library: Dict[str, Any] = Field(default_factory=dict)
    pronunciation_review: Dict[str, Any] = Field(default_factory=dict)
    notes: List[str] = Field(default_factory=list)  # information for the owner; unlike warnings, it does not stop AUTO mode


# ─── A07 QC & Delivery ────────────────────────────────────────────────────


class QCCheck(BaseModel):
    name: str
    tool: str = Field(description="ffprobe|ffmpeg|pyloudnorm|sha256|existence")
    measured: Any
    threshold: Optional[Any] = None
    passed: bool
    detail: Optional[str] = None


class A07Output(_BaseAgentOutput):
    agent_id: str = "A07"
    qc_report: List[QCCheck]
    qc_status: str = Field(description="PASS|PASS_WITH_WARNINGS|FAIL|NEEDS_OWNER_REVIEW")
    technical_errors: List[str] = Field(default_factory=list)
    delivery_readiness: str
    render_metadata: Optional[Dict[str, Any]] = None


# ─── A08 Copyright & Rights ────────────────────────────────────────────────


class AssetRights(BaseModel):
    asset_ref: str
    rights_state: str = Field(description="CLEARED|CLEARED_WITH_ATTRIBUTION|PENDING|BLOCKED")
    license_type: Optional[str] = None
    evidence_pointer: Optional[str] = None
    attribution_required: bool = False
    risk_note: Optional[str] = None
    ai_generated: bool = False  # Gap G: AI-content disclosure flag
    expires_at: Optional[str] = None  # Task 05: license expiry
    license_expired: bool = False  # Task 05: license expiry tracking


class A08Output(_BaseAgentOutput):
    agent_id: str = "A08"
    rights_report: List[AssetRights]
    attribution_list: List[str] = Field(default_factory=list)
    copyright_risk_status: str


# ─── A09 Thumbnail & Visual Design ─────────────────────────────────────────


class ThumbnailVariation(BaseModel):
    variation_id: str
    file_path: str
    concept: str
    text_options: List[str]
    palette: List[str]
    aspect_ratio: str
    width: Optional[int] = None
    height: Optional[int] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    seed: Optional[int] = None
    error: Optional[str] = None
    # Phase 8: thumbnails from real frames of the render.
    source_video: Optional[str] = None
    source_seconds: Optional[float] = None
    score: Optional[float] = None
    measures: Optional[Dict[str, Any]] = None
    checks: Optional[Dict[str, Any]] = None


class A09Output(_BaseAgentOutput):
    agent_id: str = "A09"
    thumbnails: List[ThumbnailVariation] = Field(min_length=3, max_length=3)
    review_report: Dict[str, Any]


# ─── A10 SEO & Content Optimization ───────────────────────────────────────


class KeywordRow(BaseModel):
    keyword: str
    search_volume: Optional[SourcedValue] = None
    intent: Optional[str] = None
    found_in: List[str] = Field(default_factory=list, description="where in the project the keyword was found")


class A10Output(_BaseAgentOutput):
    agent_id: str = "A10"
    titles: List[str]
    description: str
    keywords: List[KeywordRow]
    tags: List[str]
    hashtags: List[str]
    chapters: List[Dict[str, Any]] = Field(
        description="Each chapter: {title, start_seconds, end_seconds}. "
                    "Timecodes must come from A03/A07 verified data."
    )
    metadata_package: Dict[str, Any]
    # Phase 9: built from the project's own content; see app.publishing.package.
    chosen_title: Optional[str] = None
    title_sources: List[Dict[str, Any]] = Field(default_factory=list)
    description_source: Optional[str] = None
    tags_source: Optional[str] = None
    chapter_check: Dict[str, Any] = Field(default_factory=dict)
    limits: Dict[str, Any] = Field(default_factory=dict)
    ai_suggestion: Optional[Dict[str, Any]] = None
    changes_applied: List[str] = Field(default_factory=list)
    audience_report: Dict[str, Any] = Field(default_factory=dict, description="Agent 11: estimates from the cut")
    notes: List[str] = Field(default_factory=list)


# ─── A11 Social Media & Distribution ───────────────────────────────────────


class PlatformPackage(BaseModel):
    platform: str
    title: str
    description: str
    tags: List[str]
    hashtags: List[str]
    category: Optional[str] = None
    thumbnail_ref: Optional[str] = None
    video_file_ref: str
    ai_content_disclosure: Optional[str] = None  # Gap G: AI-content disclosure flag
    publishing_instructions: Optional[str] = None  # Task 07: platform-specific instructions
    aspect_ratio: Optional[str] = None  # Task 07: platform-specific aspect ratio


class A11Output(_BaseAgentOutput):
    agent_id: str = "A11"
    platform_packages: List[PlatformPackage]
    manual_delivery_path: Optional[str] = None
    publishing_checklist: Dict[str, Any]


# ─── Registry ───────────────────────────────────────────────────────────────

# ─── Phase 10: the photo agents (13-18) ───────────────────────────────────


class PhotoAgentOutput(_BaseAgentOutput):
    """Every photo agent says which engine did the work, what it did per photo, and what is left for a person."""

    model_config = ConfigDict(extra="allow")
    engine: str = Field(description="local or resolve")
    photos: List[Dict[str, Any]] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)
    manual_steps: List[Dict[str, Any]] = Field(default_factory=list)


class A13Output(PhotoAgentOutput):
    agent_id: str = "A13"


class A14Output(PhotoAgentOutput):
    agent_id: str = "A14"


class A15Output(PhotoAgentOutput):
    agent_id: str = "A15"


class A16Output(PhotoAgentOutput):
    agent_id: str = "A16"


class A17Output(PhotoAgentOutput):
    agent_id: str = "A17"


class A18Output(PhotoAgentOutput):
    agent_id: str = "A18"


AGENT_OUTPUT_MODELS = {
    "A01": A01Output,
    "A02": A02Output,
    "A03": A03Output,
    "A04": A04Output,
    "A05": A05Output,
    "A06": A06Output,
    "A07": A07Output,
    "A08": A08Output,
    "A09": A09Output,
    "A10": A10Output,
    "A11": A11Output,
    "A13": A13Output,
    "A14": A14Output,
    "A15": A15Output,
    "A16": A16Output,
    "A17": A17Output,
    "A18": A18Output,
}
