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

from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A06Output
from app.media import audio as audio_engine


class A06Real(BaseAgent):
    AGENT_ID = "A06"
    OUTPUT_MODEL = A06Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A06 audio mix plan from A02 + A08 + brief.

        `input_data["media_inventory"]` is the A02 output (for source files).
        `input_data["assets"]` is the A08 rights report (for the interlock).
        `input_data["brief"]["type"]` is the project type (for loudness target).
        """
        media: List[Dict[str, Any]] = input_data.get("media_inventory", [])
        rights_report = input_data.get("rights_report", [])
        brief = input_data.get("brief", {})
        project_type = brief.get("type", "youtube_essay")

        # Filter to unique video/audio files with audio tracks.
        with_audio = [
            m for m in media
            if m.get("duplicate_of") is None
            and (m.get("audio_tracks") or {}).get("value", 0) > 0
        ]

        if not with_audio:
            return {
                "agent_id": "A06",
                "schema_version": "0.1.0",
                "summary": "No media with audio tracks (A06 skipped).",
                "warnings": ["no audio-bearing media — A06 skipped"],
                "audio_editing_plan": {},
                "sound_design_blueprint": {},
                "music_placement": [],
                "sfx_list": [],
                "audio_qc": {"status": "SKIPPED"},
                "loudness_lufs": {"value": None, "source": "pyloudnorm", "detail": "no audio to measure"},
                "true_peak_dbtp": {"value": None, "source": "pyloudnorm", "detail": "no audio to measure"},
            }

        # Measure loudness + features on the first audio-bearing file (Phase 4
        # heuristic; Phase 5+ will measure each clip and average).
        first_file = with_audio[0]
        file_path = first_file.get("file_path", "")
        loudness = audio_engine.measure_loudness(file_path)
        features = audio_engine.analyze_audio_features(file_path)

        # A08 interlock: any music/SFX asset referenced in the mix plan must
        # be CLEARED or CLEARED_WITH_ATTRIBUTION.
        cleared_assets = {
            r["asset_ref"] for r in rights_report
            if r.get("rights_state") in {"CLEARED", "CLEARED_WITH_ATTRIBUTION"}
        }
        blocked_assets = {
            r["asset_ref"] for r in rights_report
            if r.get("rights_state") in {"PENDING", "BLOCKED"}
        }
        warnings: List[str] = []
        if blocked_assets:
            warnings.append(f"{len(blocked_assets)} asset(s) are PENDING/BLOCKED — must be cleared before final mix")

        # Music placement: a single track from frame 0 to end (Phase 4 heuristic).
        # Only place music if at least one cleared audio asset exists.
        music_placement: List[Dict[str, Any]] = []
        if cleared_assets:
            # Use the first cleared audio asset as the music track.
            track_ref = next(iter(cleared_assets))
            music_placement.append(
                {
                    "track": track_ref.split("/")[-1] if "/" in track_ref else track_ref,
                    "asset_ref": track_ref,
                    "in_seconds": 0.0,
                    "out_seconds": float(first_file.get("duration_seconds", {}).get("value", 0) or 0.0),
                    "gain_db": -12.0,  # duck under dialogue
                }
            )

        # SFX list: a placeholder (Phase 4: no SFX placement; Phase 5+: LLM-driven).
        sfx_list: List[Dict[str, Any]] = []

        # Audio QC: check loudness against the preset target.
        within, status = audio_engine.loudness_within_target(loudness.lufs, project_type)
        audio_qc = {
            "status": status,
            "lufs": loudness.lufs,
            "target_range": audio_engine.LOUDNESS_TARGETS.get(project_type),
            "within_target": within,
        }

        summary = (
            f"Audio mix plan produced. Measured: {loudness.lufs:.1f} LUFS, "
            f"true peak {loudness.true_peak_dbtp:.1f} dBTP. "
            f"QC status: {status} ({'within' if within else 'outside'} target)."
        ) if loudness.lufs is not None else "Audio mix plan produced (loudness measurement failed)."

        # Loudness/true-peak as SourcedValue dicts (the schema requires these).
        sourced_loudness = loudness.to_sourced()

        # Task 05: Audio cleanup pipeline — produce processed WAV copies.
        # Never modify original recordings. Processed audio goes to
        # 06_AI_Assets/processed_audio/.
        processed_files: List[Dict[str, Any]] = []
        audio_level_report: List[Dict[str, Any]] = []
        timeline_markers: List[Dict[str, Any]] = []
        import os
        project_root = input_data.get("project_root", "/tmp")
        processed_dir = os.path.join(project_root, "06_AI_Assets", "processed_audio")
        os.makedirs(processed_dir, exist_ok=True)

        for m in with_audio[:5]:  # process up to 5 clips
            src_path = m.get("file_path", "")
            if not src_path or not os.path.isfile(src_path):
                continue
            sha_short = (m.get("sha256") or "unknown")[:12]
            processed_path = os.path.join(processed_dir, f"{sha_short}_cleaned.wav")
            try:
                from app.media.audio_cleanup import cleanup_audio
                result = cleanup_audio(
                    input_path=src_path,
                    output_path=processed_path,
                    target_lufs=-16.0 if project_type in {"youtube_essay", "short"} else -23.0,
                )
                if result.error is None:
                    processed_files.append({
                        "source_path": src_path,
                        "processed_path": result.output_path,
                        "target_lufs": result.target_lufs,
                        "measured_lufs": result.measured_lufs,
                    })
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"audio cleanup failed for {sha_short}: {exc!r}")

            # Audio level report per clip.
            clip_features = audio_engine.analyze_audio_features(src_path)
            audio_level_report.append({
                "file_path": src_path,
                "sha256": m.get("sha256"),
                "rms": {"value": clip_features.rms, "source": "librosa"},
                "spectral_centroid": {"value": clip_features.spectral_centroid, "source": "librosa"},
                "loudness_lufs": {"value": loudness.lufs, "source": "pyloudnorm"},
                "true_peak_dbtp": {"value": loudness.true_peak_dbtp, "source": "pyloudnorm"},
            })

            # Timeline markers for manual-assisted mixing (Resolve markers).
            timeline_markers.append({
                "frame": 0,
                "color": "Blue",
                "name": f"Audio Mix: {sha_short}",
                "note": f"Target: -16 LUFS. Dialogue 0dB, Music -12dB, SFX -6dB. "
                        f"Use Fairlight for final mix.",
                "duration": 1,
            })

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
                "features": features.to_sourced(),
                # Task 05: processed audio info
                "processed_audio_files": processed_files,
                "sample_rate": 48000,  # 48 kHz for video production
                "format": "pcm_s16le",  # 16-bit PCM WAV for Resolve import
            },
            "sound_design_blueprint": {
                "ambient": "room_tone" if features.onset_count and features.onset_count < 5 else "ambient_pad",
                "sfx_count": 0,
                "ducking": True,
                # Task 05: timeline markers for manual-assisted mixing
                "timeline_markers": timeline_markers,
            },
            "music_placement": music_placement,
            "sfx_list": sfx_list,
            "audio_qc": audio_qc,
            # Task 05: detailed audio level report
            "audio_level_report": audio_level_report,
            "loudness_lufs": sourced_loudness["loudness_lufs"],
            "true_peak_dbtp": sourced_loudness["true_peak_dbtp"],
        }
