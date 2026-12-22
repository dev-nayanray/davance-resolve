"""The agent catalogue: 18 main agents, their sub-agents and 18 shared components.

This is the single source for who does what and what they may touch. The
original A01–A11 workers keep running underneath; `LEGACY_AGENTS` says which
catalogue entry each of their stages belongs to.

Sub-agent statuses are build statuses. VERIFIED is only accepted together with
the automated test that proves it (checked by test_agent_catalog.py); anything
without a test says so. The owner's own verdict is stored in `agent_settings`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Tuple

from app.workflow.qc_status import WorkStatus
from app.workflow.stages import WorkflowStage as Stage

NOT_STARTED = WorkStatus.NOT_STARTED
PARTIAL = WorkStatus.IN_PROGRESS
DONE = WorkStatus.COMPLETED_NOT_VERIFIED
VERIFIED = WorkStatus.VERIFIED


@dataclass(frozen=True)
class SubAgent:
    id: str
    name: str
    status: WorkStatus = NOT_STARTED
    evidence: Optional[str] = None  # "test_file.py::test_name", required for VERIFIED
    note: Optional[str] = None


@dataclass(frozen=True)
class Component:
    """A main agent or a shared component."""

    id: str
    name: str
    group: str  # "video", "photo" or "shared"
    role: str
    stages: FrozenSet[Stage] = frozenset()
    writes: FrozenSet[str] = frozenset()  # project folders it may create files in
    uses_ai: bool = False
    sub_agents: Tuple[SubAgent, ...] = field(default_factory=tuple)
    status: WorkStatus = NOT_STARTED
    note: Optional[str] = None

    @property
    def is_shared(self) -> bool:
        return self.group == "shared"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _agent(number: int, name: str, group: str, role: str, subs: List[tuple], **options) -> Component:
    agent_id = f"agent-{number:02d}"
    return Component(
        id=agent_id, name=name, group=group, role=role,
        sub_agents=tuple(SubAgent(f"{agent_id}/{_slug(s[0])}", *s) for s in subs),
        stages=frozenset(options.pop("stages", ())), writes=frozenset(options.pop("writes", ())), **options,
    )


def _shared(name: str, role: str, status: WorkStatus, note: Optional[str] = None, **options) -> Component:
    return Component(
        id=f"shared/{_slug(name)}", name=name, group="shared", role=role, status=status, note=note,
        stages=frozenset(options.pop("stages", ())), writes=frozenset(options.pop("writes", ())), **options,
    )


MAIN_AGENTS: Tuple[Component, ...] = (
    _agent(1, "Main Director & Production Planning", "video", "Runs the production: research, script, storyboard and plan.", [
        ("Research", VERIFIED, "test_research.py::test_built_in_rules_separate_fact_interpretation_legend_and_disputed",
         "Reports from the sources you add; built-in rules until an AI provider is chosen."),
        ("Fact-Checking", VERIFIED, "test_research.py::test_a_made_up_quote_is_rejected_and_never_shown_as_a_finding"),
        ("Creative Director", NOT_STARTED, None, "Needs an AI provider."),
        ("Scriptwriting", PARTIAL, None, "Outline from approved research only, each line naming its finding; the wording needs an AI provider or you."),
        ("Storyboard", PARTIAL, None, "One panel per section with the shots it needs; no drawings."),
        ("Production Planning", VERIFIED, "test_phase6.py::test_plan_from_brief_and_approved_research",
         "Direction, script outline, storyboard and the schedule of steps and approvals."),
    ], stages=[Stage.PROJECT_INTAKE], uses_ai=True),
    _agent(2, "Camera & Media Metadata", "video", "Identifies cameras, imports media and reads its technical data.", [
        ("Camera Identification", VERIFIED, "test_phase6.py::test_camera_and_technical_fields_come_from_the_file",
         "From the file's metadata; only FFmpeg-tagged test clips so far."),
        ("Metadata Extraction", VERIFIED, "test_phase3.py::test_extract_metadata_returns_sourced_values"),
        ("Camera Profile", VERIFIED, "test_phase6.py::test_camera_and_technical_fields_come_from_the_file", "Unknown when the file does not say; never guessed."),
        ("Media Import", VERIFIED, "test_media_management.py::test_original_files_unchanged_after_scan"),
        ("Media Organization", DONE, None, "Creates the project folder structure; does not sort by scene."),
        ("Proxy Preparation", VERIFIED, "test_phase6.py::test_media_scan_makes_proxies_once_and_leaves_originals_alone"),
    ], stages=[Stage.MEDIA_SCAN], writes=["08_Proxy_Media"]),
    _agent(3, "Footage Analysis & Vision", "video", "Finds scenes, shots, defects and the best takes.", [
        ("Scene Detection", VERIFIED, "test_core_defects.py::test_scene_cuts_are_found_where_the_footage_changes"),
        ("Shot Detection", PARTIAL, None, "Uses the scene cuts."),
        ("Blur & Focus", VERIFIED, "test_phase6.py::test_each_test_clip_gets_the_right_verdict", "Thresholds not yet tuned on your footage."),
        ("Exposure Analysis", VERIFIED, "test_phase6.py::test_each_test_clip_gets_the_right_verdict"),
        ("Camera Movement", VERIFIED, "test_phase6.py::test_each_test_clip_gets_the_right_verdict", "Tells shake from a smooth pan."),
        ("Duplicate Detection", VERIFIED, "test_phase6.py::test_near_duplicate_keeps_the_better_file", "Several frames per clip."),
        ("Best Shot Selection", PARTIAL, None, "Measured score with keep / check / reject; not yet compared with your labelled shots."),
    ], stages=[Stage.FOOTAGE_ANALYSIS]),
    _agent(4, "Video Editing & Storytelling", "video", "Builds the timeline, highlights and shorts.", [
        ("B-Roll Research & Shot Selection", PARTIAL, None,
         "Cutaways rotate through the kept B-roll, best-scored first; it does not judge what a clip shows. Pin a clip to a section."),
        ("Timeline Editing", VERIFIED, "test_phase7.py::test_roles_cutaways_and_your_tag",
         "A-roll on V1, cutaways on V2, sections from the plan; your changes survive a rerun."),
        ("A-Roll Selection", VERIFIED, "test_phase7.py::test_speech_rule_tells_speech_from_tone_and_noise",
         "Speech found in the sound by a measured rule; not tested on your own recordings."),
        ("Multi-Camera", VERIFIED, "test_phase7.py::test_multicam_switches_between_angles_recorded_together",
         "Synced by recording time from the files, not by sound."),
        ("Cinematic Highlight", VERIFIED, "test_phase7.py::test_highlight_is_about_two_minutes_when_there_is_footage",
         "Best-scored kept shots in recording order; says when footage is short."),
        ("Shorts", VERIFIED, "test_phase7.py::test_render_step_makes_and_checks_the_highlight_and_short",
         "9:16 by centre crop; no smart reframing."),
        ("Transition & Speed-Ramp", PARTIAL, None, "Dissolves at section changes when there is media for them; no speed ramps."),
    ], stages=[Stage.EDITING_PLAN], uses_ai=True),
    _agent(5, "Color Correction", "video", "Technical colour: exposure, balance, colour space, matching.", [
        ("Exposure Correction", VERIFIED, "test_phase7.py::test_a_correction_that_cannot_reach_the_target_fails_its_check",
         "Applied in Resolve as node 1's CDL; real Resolve not verified."),
        ("White Balance", VERIFIED, "test_phase7.py::test_blue_cast_is_corrected_and_checked_on_the_frames",
         "Grey world; wrong for a scene that is mostly one colour, which is flagged."),
        ("Color Space Transform", PARTIAL, None, "Log footage gets its conversion LUT on node 1; no HDR transform."),
        ("Technical LUT", PARTIAL, None, "The conversion LUT the camera metadata names, if the file is in the LUT folder."),
        ("Camera Matching", VERIFIED, "test_phase7.py::test_grade_matches_cameras_and_plans_the_nodes",
         "Brightness and balance matched to the A-roll camera; not skin tones."),
        ("Technical Color QC", VERIFIED, "test_phase7.py::test_white_balance_never_pushes_highlights_into_clipping",
         "The correction applied to sampled frames and measured again."),
    ], stages=[Stage.COLOR], uses_ai=True),
    _agent(6, "Cinematic Color Grading", "video", "Creative look, LUTs, node graphs and colour references.", [
        ("Cinematic Grading", VERIFIED, "test_phase7.py::test_colour_step_uses_the_look_you_chose", "Four looks as CDLs; you choose."),
        ("Look Development", PARTIAL, None, "Fixed presets; no look made from a reference."),
        ("Shot Matching", PARTIAL, None, "Through Agent 5's per-camera correction."),
        ("LUT Library", PARTIAL, None, "A creative .cube from the LUT folder on node 3; the files are not managed."),
        ("Node Graph", VERIFIED, "test_phase7.py::test_look_nodes_apply_when_the_clip_has_them_and_are_a_manual_step_when_not",
         "Node 1 correction, 2 look, 3 LUT. Resolve's scripting cannot add nodes: a missing node is a manual step."),
        ("Color Reference",), ("Creative Color QC",),
    ], note="Runs inside the colour step, which Agent 5 is responsible for."),
    _agent(7, "Audio & Sound Design", "video", "Cleans, designs and mixes the sound.", [
        ("Audio Cleanup", VERIFIED, "test_core_defects.py::test_cleanup_does_not_silence_a_quiet_recording"),
        ("Noise Reduction", VERIFIED, "test_phase8.py::test_noise_reduction_follows_the_recording",
         "Strength from the recording's own background; checked by measurement, not yet judged by ear."),
        ("Voice Enhancement",),
        ("Music Selection", VERIFIED, "test_phase8.py::test_library_uses_only_cleared_files_and_matches_the_mood",
         "Cleared files only; matched to the mood on measured tempo and note density."),
        ("Ambient Sound", VERIFIED, "test_phase8.py::test_the_mix_ducks_music_keeps_ambient_in_pauses_and_meets_loudness"),
        ("Sound Effects", DONE, None, "Cleared effects at section changes when the brief asks; not judged by ear."),
        ("Audio Mixing", VERIFIED, "test_phase8.py::test_the_mix_ducks_music_keeps_ambient_in_pauses_and_meets_loudness"),
        ("Audio QC", VERIFIED, "test_core_defects.py::test_stereo_loudness_agrees_with_ffmpeg"),
    ], stages=[Stage.AUDIO], writes=["06_AI_Assets"]),
    _agent(8, "Voiceover & Subtitle", "video", "Voiceover, transcription, subtitles and translation.", [
        ("AI Voiceover", PARTIAL, None, "Your own recording, placed in the pauses, or a free draft computer voice. "
                                        "A paid AI voice needs your approval and is not set up."),
        ("Speech Recognition", VERIFIED, "test_phase8.py::test_speech_recognition_times_your_text_on_a_real_voice",
         "faster-whisper (optional `transcription` extra, model WHISPER_MODEL, default small), only on clips where "
         "speech was found. Your text keeps its words and takes the heard words' times. The test skips where the "
         "extra is not installed (CI)."),
        ("Subtitle Generation", VERIFIED, "test_phase8.py::test_subtitles_follow_the_cut_and_the_rules"),
        ("Translation", PARTIAL, None, "Through the AI adapter; only the free mock provider is tested, so no real "
                                       "translation is verified."),
        ("Pronunciation Review", VERIFIED, "test_phase8.py::test_pronunciation_list_shows_where_each_word_is_heard"),
        ("Caption Synchronization", VERIFIED, "test_phase8.py::test_subtitle_timing_is_checked_against_the_sound"),
    ], note="Runs inside the audio step (stage 11), which Agent 7 owns: subtitles need the finished voice track."),
    _agent(9, "Thumbnail & Visual Design", "video", "Thumbnails, titles, motion graphics and maps.", [
        ("Thumbnail Design", VERIFIED, "test_phase8.py::test_thumbnails_come_from_real_frames_away_from_graphics",
         "Real frames of the render; the drawn-background path stays only for when there is no render."),
        ("Visual Composition", VERIFIED, "test_phase8.py::test_thumbnails_come_from_real_frames_away_from_graphics"),
        ("Typography", VERIFIED, "test_phase8.py::test_graphics_are_drawn_timed_and_readable"),
        ("Branding",),
        ("Motion Graphics", VERIFIED, "test_phase8.py::test_audio_step_makes_mixes_and_subtitles_and_the_render_uses_them",
         "Title, name captions, place cards and end card with fades, in the render; placed in Resolve on a track."),
        ("Fusion", PARTIAL, None, "Template names are planned; none is verified in Resolve."),
        ("Map Animation", PARTIAL, None, "A place card with coordinates; an animated map needs your Fusion template."),
        ("VFX",),
    ], stages=[Stage.FUSION, Stage.THUMBNAIL], writes=["10_Thumbnails"], uses_ai=True),
    _agent(10, "SEO & Publishing", "video", "Titles, description, keywords, chapters and platform packages.", [
        ("SEO", VERIFIED, "test_phase9.py::test_the_package_is_built_from_the_project_not_templates",
         "Built from the project's own content; YouTube limits checked. No keyword tool is connected."),
        ("Title", VERIFIED, "test_phase9.py::test_the_package_is_built_from_the_project_not_templates",
         "From your title, places, people, the strongest phrase and the first words; each says where it came from. "
         "An AI provider's text is only a marked suggestion; the mock's is never used."),
        ("Description", VERIFIED, "test_phase9.py::test_the_package_is_built_from_the_project_not_templates",
         "Goal or topic, what is said, chapters, people, places and credits."),
        ("Keyword", VERIFIED, "test_phase9.py::test_keywords_come_from_the_project_and_have_no_invented_volume",
         "Found in the project's text; search volume is unknown (no keyword tool is connected)."),
        ("Chapter", VERIFIED, "test_phase9.py::test_chapters_start_at_zero_follow_the_edit_and_meet_youtube_rules",
         "The edit's sections at their real times, with YouTube's rules (0:00, at least 3, 10 s each)."),
        ("Publishing Preparation", VERIFIED, "test_thumbnail_seo_social.py::test_a11_produces_three_platform_packages"),
    ], stages=[Stage.SEO, Stage.SOCIAL_PUBLISHING_PACKAGE], writes=["11_SEO_Package"], uses_ai=True),
    _agent(11, "Viral & Audience Growth", "video", "Hooks, retention and performance suggestions.", [
        ("Hook Detection", VERIFIED, "test_phase9.py::test_audience_report_is_estimates_with_timecodes",
         "Time to the first words, picture changes in the first 15 s, a suggested opening line. Estimates."),
        ("Audience Retention", VERIFIED, "test_phase9.py::test_audience_report_is_estimates_with_timecodes",
         "Long shots, long gaps in speech, long talk with no cutaway, with timecodes. Estimates, not viewer data."),
        ("Highlight Selection", VERIFIED, "test_phase9.py::test_audience_report_is_estimates_with_timecodes",
         "One moment from each of the clips with the highest shot scores."),
        ("Shorts/Reels Opportunity", VERIFIED, "test_phase9.py::test_audience_report_is_estimates_with_timecodes",
         "Whole sentences, 15–60 s, ranked by the project's keywords."),
        ("Content Performance", NOT_STARTED, None, "Needs an analytics account (your decision); shown as not available."),
        ("Engagement Analysis", NOT_STARTED, None, "Needs an analytics account (your decision); shown as not available."),
    ], note="Runs inside the SEO step (stage 19), which Agent 10 owns: its report is part of the package."),
    _agent(12, "Manual Review & Human Control", "video", "Prepares reviews and protects manual work.", [
        ("Manual Review", VERIFIED,
         "test_phase9.py::test_review_revision_compare_reject_approve_and_nothing_leaves_before_approval",
         "Review page: package, audience report, decisions; download and delivery locked until you approve."),
        ("Revision Management", VERIFIED,
         "test_phase9.py::test_review_revision_compare_reject_approve_and_nothing_leaves_before_approval",
         "A revision request with words to require or avoid, keywords and a comment reruns the SEO step."),
        ("Approval Coordination", VERIFIED, "test_owner_control.py::test_pending_approvals_list_exactly_what_is_waiting"),
        ("Version Comparison", VERIFIED, "test_phase9.py::test_compare_shows_what_changed"),
        ("Manual Override", VERIFIED, "test_phase9.py::test_revision_words_and_your_overrides_are_applied",
         "Your title, description, tags and chapter names are kept for every later run until you clear them."),
    ]),
    _agent(13, "Photo Management & Analysis", "photo", "Photo intake, metadata, analysis and edit plan.", [
        ("Photo Intake",), ("Image Metadata",), ("Photo Analysis",), ("Editing Plan",), ("Photo Project Management",),
    ]),
    _agent(14, "Portrait & Retouching", "photo", "Natural portrait retouching.", [
        ("Skin Retouching",), ("Blemish Removal",), ("Eye & Hair",), ("Portrait Lighting",), ("Natural Texture",),
    ]),
    _agent(15, "Color & Lighting", "photo", "RAW development and photo colour.", [
        ("RAW Development",), ("Exposure",), ("White Balance",), ("Color Correction",), ("Creative Photo Grading",), ("ICC Profile",),
    ]),
    _agent(16, "Photo Manipulation & Compositing", "photo", "Masks, layers, background and object work.", [
        ("Background Removal",), ("Object Removal",), ("Object Insertion",), ("Masking",), ("Layer Management",),
        ("Compositing",), ("Perspective & Lighting",),
    ]),
    _agent(17, "Commercial & Creative Design", "photo", "Product, advertising, fashion and social design.", [
        ("Product Photography",), ("Advertising Design",), ("Fashion Visual",), ("Social Media Design",), ("Brand Graphics",),
        ("Poster Design",),
    ]),
    _agent(18, "Photo QC & Finishing", "photo", "Checks and exports finished photos.", [
        ("Sharpness QC",), ("Noise QC",), ("Retouching Artifact QC",), ("Mask & Layer QC",), ("Color QC",), ("Export Verification",),
    ]),
)

SHARED_COMPONENTS: Tuple[Component, ...] = (
    _shared("Master Orchestrator", "Coordinates all agents.", DONE),
    _shared("Resolve Controller", "Controls DaVinci Resolve.", PARTIAL, "Not tested against a real Resolve.",
            stages=[Stage.RESOLVE_TIMELINE], writes=["07_Resolve_Project"]),
    _shared("Video Engine Adapter", "Connects video software and renders.", PARTIAL, "Test renders use FFmpeg; Resolve renders are not tested.",
            stages=[Stage.RENDER], writes=["09_Exports"]),
    _shared("Photo Engine Adapter", "Connects photo software.", NOT_STARTED),
    _shared("Workflow Scheduler", "Schedules tasks.", DONE),
    _shared("Task & Dependency Manager", "Tracks tasks and handoffs.", DONE),
    _shared("Asset Manager", "Manages media and assets.", PARTIAL),
    _shared("Camera Profile Manager", "Keeps camera settings.", NOT_STARTED),
    _shared("LUT & Color Preset Manager", "Manages LUTs and presets.", NOT_STARTED),
    _shared("QC Engine", "Automated technical checks.", DONE, stages=[Stage.PRE_RENDER_QC, Stage.POST_RENDER_QC]),
    _shared("Copyright Registry", "Tracks licences and rights.", DONE, stages=[Stage.RIGHTS_INTAKE, Stage.FINAL_RIGHTS_REVIEW]),
    _shared("Backup Manager", "Backup and recovery.", PARTIAL, "Manual database backup only."),
    _shared("Version Manager", "Version history.", PARTIAL, "Versions are recorded; no compare or rollback screen."),
    _shared("Permission Manager", "Controls access.", DONE),
    _shared("Human Approval Engine", "Records owner approvals.", DONE),
    _shared("Export & Delivery Manager", "Packages the final files.", DONE,
            stages=[Stage.PUBLISHING_OR_MANUAL, Stage.FINAL_DELIVERY], writes=["11_SEO_Package", "13_Reports"]),
    _shared("Logging & Monitoring Engine", "Monitors the system.", PARTIAL),
    _shared("Cost & API Usage Manager", "Tracks API and processing cost.", PARTIAL, "Cost is recorded; there is no cost screen or limit."),
)

COMPONENTS: Dict[str, Component] = {c.id: c for c in (*MAIN_AGENTS, *SHARED_COMPONENTS)}
SUB_AGENTS: Dict[str, SubAgent] = {s.id: s for a in MAIN_AGENTS for s in a.sub_agents}

# Every stage that runs work, and the component responsible for it.
COMPONENT_BY_STAGE: Dict[Stage, Component] = {stage: c for c in COMPONENTS.values() for stage in c.stages}

# The original worker ids and the catalogue entries that replace them.
LEGACY_AGENTS: Dict[str, Tuple[str, ...]] = {
    "A01": ("agent-01", "shared/master-orchestrator"),
    "A02": ("agent-02", "agent-03"),
    "A03": ("agent-04",),
    "A04": ("agent-05", "agent-06"),
    "A05": ("agent-09",),
    "A06": ("agent-07",),
    "A07": ("shared/qc-engine",),
    "A08": ("shared/copyright-registry",),
    "A09": ("agent-09",),
    "A10": ("agent-10",),
    "A11": ("agent-10", "shared/export-delivery-manager"),
}


def agent_status(agent: Component) -> WorkStatus:
    """Build status of a main agent: never better than its weakest sub-agent."""
    if not agent.sub_agents:
        return agent.status
    statuses = {s.status for s in agent.sub_agents}
    if statuses == {NOT_STARTED}:
        return NOT_STARTED
    if statuses == {VERIFIED}:
        return VERIFIED
    return DONE if statuses <= {DONE, VERIFIED} else PARTIAL
