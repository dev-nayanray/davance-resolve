"""Real A06 Audio & Sound Design agent.

Phase 4 implementation. Uses librosa + pyloudnorm to MEASURE:
  - Integrated loudness (LUFS) per ITU-R BS.1770-4
  - True peak (dBTP)
  - RMS energy
  - Spectral centroid (brightness)
  - Onset count (rhythmic activity)
  - Silence detection (ffmpeg silencedetect)

Every measured value carries `source: "pyloudnorm"` or `source: "librosa"`
so the source-of-truth validator accepts it. The LLM cannot invent loudness
numbers — pyloudnorm is the SOLE source.

Also enforces the A08 interlock: licensed music/SFX referenced in the mix
plan must have `rights_state` in {CLEARED, CLEARED_WITH_ATTRIBUTION}. Any
PENDING or BLOCKED asset referenced in the mix plan produces a warning and
is flagged for A08 review.

Phase 4: deterministic mix plan, no LLM. Phase 5+ can swap in an LLM for the
creative mix decisions while keeping the measured loudness/peak values.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from app.agents.base import BaseAgent
from app.agents.schemas import A06Output
from app.media import audio as audio_engine
from app.media.audio_cleanup import cleanup_audio
from app.sound.library import kind_of

AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff"}
CLEARED_STATES = {"CLEARED", "CLEARED_WITH_ATTRIBUTION"}


def _is_music(asset_ref: str) -> bool:
    """True for an audio file kept as music: in 05_Stock_Media, or "music" in its path.

    Camera footage and voice recordings are audio-bearing too, but must never
    be laid under the timeline as a music bed.
    """
    path = asset_ref.replace("\\", "/").lower()
    return os.path.splitext(path)[1] in AUDIO_EXTENSIONS and ("05_stock_media" in path or "music" in path)


class A06Real(BaseAgent):
    AGENT_ID = "A06"
    OUTPUT_MODEL = A06Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A06 audio mix plan from A02 + A08 + brief.

        `input_data["media_inventory"]` is the A02 output (for source files).
        `input_data["rights_report"]` is the A08 rights report (for the interlock).
        `input_data["brief"]["render_preset"]` selects the loudness target.
        """
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        rights_report = input_data.get("rights_report", [])
        brief = input_data.get("brief", {})
        preset = brief.get("render_preset") or "youtube_16x9"
        target_lufs = -23.0 if preset == "master" else -16.0

        # Filter to unique video/audio files with audio tracks.
        # Library sounds (music, ambient, effects, narration) are placed by the mix, not cleaned as clips.
        with_audio = [
            m for m in media
            if m.get("duplicate_of") is None
            and (m.get("audio_tracks") or {}).get("value", 0) > 0
            and kind_of(m.get("file_path") or "") is None
        ]
        if not with_audio:
            return self._no_sound("None of the clips has an audio track.", [])

        warnings: List[str] = []
        blocked_assets = {r["asset_ref"] for r in rights_report if r.get("rights_state") in {"PENDING", "BLOCKED"}}
        if blocked_assets:
            warnings.append(f"{len(blocked_assets)} asset(s) are PENDING/BLOCKED — must be cleared before final mix")

        # Processed audio is written as new files; originals are never modified.
        processed_dir = os.path.join(input_data.get("project_root", "/tmp"), "06_AI_Assets", "processed_audio")
        processed_files: List[Dict[str, Any]] = []
        level_report: List[Dict[str, Any]] = []
        timeline_markers: List[Dict[str, Any]] = []
        first_loudness: Optional[audio_engine.LoudnessMeasurement] = None
        first_features: Optional[audio_engine.AudioFeatures] = None

        for item in with_audio:
            source = item.get("file_path", "")
            name = os.path.basename(source.replace("\\", "/")) or "clip"
            loudness = audio_engine.measure_loudness(source)
            features = audio_engine.analyze_audio_features(source)
            sourced = loudness.to_sourced()
            level_report.append({
                "file_path": source,
                "sha256": item.get("sha256"),
                "silent": loudness.silent,
                "rms": {"value": features.rms, "source": "librosa"},
                "spectral_centroid": {"value": features.spectral_centroid, "source": "librosa"},
                **sourced,
            })
            if loudness.silent:
                warnings.append(f"{name} has an audio track but it is silent")
                continue
            if first_loudness is None:
                first_loudness, first_features = loudness, features

            cleaned = cleanup_audio(
                input_path=source,
                output_path=os.path.join(processed_dir, f"{(item.get('sha256') or 'unknown')[:12]}_cleaned.wav"),
                target_lufs=target_lufs,
            )
            if cleaned.error:
                warnings.append(f"audio clean-up failed for {name}: {cleaned.error}; the original audio is used")
            else:
                if cleaned.reduction_rejected:  # a clean recording needs none: that is not a warning
                    warnings.append(f"{name}: {cleaned.reduction_reason}")
                processed_files.append({
                    "source_path": source,
                    "source_sha256": item.get("sha256"),
                    "processed_path": cleaned.output_path,
                    "target_lufs": cleaned.target_lufs,
                    "measured_lufs": cleaned.measured_lufs,
                    "noise_reduction_applied": cleaned.noise_reduction_applied,
                    "noise_reduction": cleaned.report(),
                })

            # Timeline markers for manual-assisted mixing (Resolve markers).
            timeline_markers.append({
                "frame": 0,
                "color": "Blue",
                "name": f"Audio Mix: {name}",
                "note": f"Target: {target_lufs:g} LUFS. Dialogue 0dB, Music -12dB, SFX -6dB. "
                        "Use Fairlight for final mix.",
                "duration": 1,
            })

        if first_loudness is None or first_features is None:
            return self._no_sound("Every audio track is silent.", level_report)

        # Agents 7 and 8 on the edit: mixes, narration and subtitles of every cut.
        from app.sound.finish import finish_sound

        finished = finish_sound(input_data, processed_files, preset)
        warnings.extend(finished.pop("warnings", []))
        notes = finished.pop("notes", [])

        # One music bed under the whole edit, only from a rights-cleared music file.
        music = sorted(
            r["asset_ref"] for r in rights_report
            if r.get("rights_state") in CLEARED_STATES and _is_music(r["asset_ref"])
        )
        music_placement: List[Dict[str, Any]] = []
        chosen = finished.get("music_path")
        if chosen:
            music = [chosen]
        if music and finished.get("sound_library", {}).get("music", {}).get("reason") == "the brief asks for no music":
            music = []
        if music:
            timeline = (input_data.get("editing_plan") or {}).get("timeline_structure") or {}
            clip_total = sum(float((m.get("duration_seconds") or {}).get("value") or 0) for m in with_audio)
            music_placement.append({
                "track": os.path.basename(music[0].replace("\\", "/")),
                "asset_ref": music[0],
                "in_seconds": 0.0,
                "out_seconds": float(timeline.get("total_duration_seconds") or clip_total),
                "gain_db": -12.0,  # duck under dialogue
            })

        # QC judges what will be used: the processed audio, or the original
        # where processing failed. The worst clip decides the status.
        by_source = {p["source_path"]: p["measured_lufs"] for p in processed_files}
        used = [
            by_source.get(row["file_path"], row["loudness_lufs"]["value"])
            for row in level_report if not row["silent"]
        ]
        order = {"PASS": 0, "WARN": 1, "FAIL": 2}
        results = [(audio_engine.loudness_within_target(value, preset)[1], value) for value in used]
        status, worst_lufs = max(results, key=lambda r: order[r[0]])
        low, high = audio_engine.LOUDNESS_TARGETS.get(preset, (-18.0, -14.0))

        peak = first_loudness.true_peak_dbtp
        if first_loudness.lufs is None:
            measured = f"loudness could not be measured ({first_loudness.error or 'unknown reason'})"
        else:
            measured = f"first clip measured at {first_loudness.lufs:.1f} LUFS"
            measured += f", true peak {peak:.1f} dBTP" if peak is not None else ""
        summary = (
            f"Audio mix plan produced for {len(level_report)} clip(s); {measured}. "
            f"{len(processed_files)} cleaned to {target_lufs:g} LUFS. QC status: {status}."
        )

        sourced_first = first_loudness.to_sourced()
        onsets = first_features.onset_count
        return {
            "agent_id": "A06",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": warnings,
            "audio_editing_plan": {
                "dialogue_gain_db": 0.0,
                "music_gain_db": -12.0,
                "sfx_gain_db": -6.0,
                "denoise": True,
                "limiter": True,
                "target_lufs": target_lufs,
                "features": first_features.to_sourced(),
                "processed_audio_files": processed_files,
                "sample_rate": 48000,  # 48 kHz for video production
                "format": "pcm_s16le",  # 16-bit PCM WAV for Resolve import
            },
            "sound_design_blueprint": {
                "ambient": "room_tone" if onsets and onsets < 5 else "ambient_pad",
                "sfx_count": 0,
                "ducking": True,
                "timeline_markers": timeline_markers,
            },
            "music_placement": music_placement,
            "sfx_list": [],
            "audio_qc": {
                "mixes_within_target": {k: m.get("within_target") for k, m in (finished.get("mixes") or {}).items()},
                "subtitle_timing": {k: v["timing"]["status"] for k, v in (finished.get("subtitles") or {}).items()},
                "status": status,
                "lufs": worst_lufs,
                "target_range": [low, high],
                "within_target": status == "PASS",
            },
            "audio_level_report": level_report,
            "mixes": finished.get("mixes") or {},
            "subtitles": finished.get("subtitles") or {},
            "transcripts": finished.get("transcripts") or [],
            "narration": finished.get("narration") or {},
            "sound_library": finished.get("sound_library") or {},
            "pronunciation_review": finished.get("pronunciation_review") or {},
            "notes": notes,
            "loudness_lufs": sourced_first["loudness_lufs"],
            "true_peak_dbtp": sourced_first["true_peak_dbtp"],
        }

    @staticmethod
    def _no_sound(reason: str, level_report: List[Dict[str, Any]]) -> Dict[str, Any]:
        """A valid plan for footage without sound; the owner confirms it at the audio gate."""
        nothing = {"value": None, "source": "pyloudnorm", "detail": "no audio to measure"}
        return {
            "agent_id": "A06",
            "schema_version": "0.1.0",
            "summary": f"{reason} The video will be delivered without sound unless audio is added.",
            "warnings": [f"{reason} Approving this step confirms a silent video."],
            "audio_editing_plan": {"silent": True, "processed_audio_files": []},
            "sound_design_blueprint": {},
            "music_placement": [],
            "sfx_list": [],
            "audio_qc": {"status": "NO_AUDIO", "reason": reason},
            "audio_level_report": level_report,
            "loudness_lufs": dict(nothing),
            "true_peak_dbtp": dict(nothing),
        }
