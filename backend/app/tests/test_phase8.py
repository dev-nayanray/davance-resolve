"""Phase 8: Agents 7-9. Adaptive clean-up and loudness per clip, music / ambient / effects from cleared files,
the mix of each cut, narration, subtitles through the cuts with a timing check, translation, graphics, thumbnails
from real frames, the Finish page, and the Resolve commands that place graphics and stems."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app.db.models import AgentOutput, Render
from app.media import activity
from app.media.audio import measure_loudness
from app.media.audio_cleanup import cleanup_audio, reduction_for
from app.sound import library
from app.sound.mix import build_mix
from app.tests.test_phase7 import _clip, _speech_like, _tags, _wav
from app.tests.test_resolve_conform import stand_in  # noqa: F401 - the Resolve stand-in fixture
from app.voice import narration, subtitles, transcripts
from app.workflow.stages import WorkflowStage

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed")

RATE = 16000


def _bursts(seconds: float, on: list, noise: float = 0.0, level: float = 0.5, seed: int = 3) -> np.ndarray:
    """Speech-like sound only inside the `on` windows, over optional background noise."""
    out = np.zeros(int(seconds * RATE))
    talk = _speech_like(seconds, seed=seed)
    talk = talk / np.abs(talk).max() * level
    for s, e in on:
        out[int(s * RATE):int(e * RATE)] = talk[int(s * RATE):int(e * RATE)]
    if noise:
        out += np.random.default_rng(seed).normal(scale=noise, size=len(out))
    return out


def _raw_wav(path: Path, samples: np.ndarray, rate: int = RATE) -> str:
    sf.write(str(path), samples.astype(np.float32), rate, subtype="PCM_16")
    return str(path)


def _clicks(path: Path, bpm: float, seconds: float = 20.0) -> str:
    """A click track at `bpm` (librosa finds its tempo)."""
    rate = 22050
    out = np.zeros(int(seconds * rate))
    step = 60.0 / bpm
    t = 0.0
    click = np.sin(2 * np.pi * 1000 * np.arange(int(0.03 * rate)) / rate) * np.hanning(int(0.03 * rate))
    while t < seconds - 0.05:
        i = int(t * rate)
        out[i:i + len(click)] += click * 0.6
        t += step
    return _raw_wav(path, out, rate)


@pytest.fixture(scope="module")
def sounds(tmp_path_factory):
    d = tmp_path_factory.mktemp("p8")
    (d / "music").mkdir()
    return {
        "dir": d,
        "noisy": _raw_wav(d / "noisy.wav", _bursts(10, [(0.5, 3.5), (5, 9)], noise=0.02)),
        "clean": _raw_wav(d / "clean.wav", _bursts(10, [(0.5, 3.5), (5, 9)], noise=0.0003)),
        "voice": _raw_wav(d / "voice.wav", _bursts(12, [(0, 3), (6, 9)], noise=0.001)),
        "slow": _clicks(d / "music" / "slow.wav", 72),
        "fast": _clicks(d / "music" / "fast.wav", 150),
        "ambient": _raw_wav(d / "ambient.wav", np.random.default_rng(5).normal(scale=0.05, size=6 * RATE)),
    }


# ─── Agent 7: clean-up, loudness, library, mix ────────────────────────────


def test_activity_finds_where_the_sound_is(sounds):
    found = activity.analyse(sounds["voice"])
    assert len(found.segments) == 2, found.segments
    (s1, e1), (s2, e2) = found.segments
    assert abs(s1 - 0) < 0.3 and abs(e1 - 3) < 0.4 and abs(s2 - 6) < 0.3 and abs(e2 - 9) < 0.4
    assert found.snr_db > 30
    assert activity.gaps(found.segments, 12.0, 2.0)[0][0] == pytest.approx(e1, abs=0.01)


def test_noise_reduction_follows_the_recording(sounds, tmp_path):
    assert reduction_for(40) == 0 and reduction_for(20) == 25 and reduction_for(5) == 30
    noisy = cleanup_audio(sounds["noisy"], str(tmp_path / "noisy.wav"), target_lufs=-16.0)
    assert noisy.error is None and noisy.noise_reduction_applied
    assert noisy.reduction_db == reduction_for(noisy.snr_before_db) > 0
    assert noisy.snr_after_db >= noisy.snr_before_db, "it must make the voice stand out more, not less"
    assert noisy.noise_floor_after_db < noisy.noise_floor_before_db - 3, "the background is lower than before"
    clean = cleanup_audio(sounds["clean"], str(tmp_path / "clean.wav"), target_lufs=-16.0)
    assert clean.error is None and not clean.noise_reduction_applied and "clean recording" in clean.reduction_reason
    assert not noisy.reduction_rejected and not clean.reduction_rejected, "a clean recording needing none is not a refusal"
    # Forced onto a clean recording, a heavy reduction is judged on its own and may be refused, never silently kept.
    forced = cleanup_audio(sounds["clean"], str(tmp_path / "forced.wav"), target_lufs=-16.0, noise_reduction_db=30)
    assert forced.error is None and forced.reduction_rejected != forced.noise_reduction_applied
    for result in (noisy, clean):
        assert result.loudness_within_1lu and abs(result.measured_lufs + 16.0) <= 1.0


def test_library_uses_only_cleared_files_and_matches_the_mood(sounds, tmp_path):
    assert library.kind_of("/p/05_Stock_Media/music/a.mp3") == "music"
    assert library.kind_of("/p/05_Stock_Media/sfx/whoosh.wav") == "sfx"
    assert library.kind_of("/p/03_Audio/voiceover/vo1.wav") == "voiceover"
    assert library.kind_of("/p/05_Stock_Media/ambience_forest.wav") == "ambient"
    assert library.kind_of("/p/02_Raw_Footage/a.mp4") is None
    report = [{"asset_ref": sounds["slow"], "rights_state": "CLEARED"},
              {"asset_ref": sounds["fast"], "rights_state": "CLEARED_WITH_ATTRIBUTION", "license_type": "CC-BY-4.0"},
              {"asset_ref": sounds["ambient"].replace("ambient", "ambient"), "rights_state": "PENDING"}]
    cleared = library.cleared_sounds(report)
    assert [r["file"] for r in cleared["music"]] == ["fast.wav", "slow.wav"]
    calm = library.choose_music(cleared["music"], {"music_mood": "calm"})
    energetic = library.choose_music(cleared["music"], {"music_mood": "energetic"})
    assert calm["chosen"]["file"] == "slow.wav" and energetic["chosen"]["file"] == "fast.wav", (calm, energetic)
    assert "beats a minute" in calm["reason"]
    assert library.choose_music(cleared["music"], {"music_track": "fast.wav"})["chosen"]["file"] == "fast.wav"
    assert library.choose_music(cleared["music"], {"music_track": "none"})["chosen"] is None
    assert library.choose_music([], {})["chosen"] is None


def test_the_mix_ducks_music_keeps_ambient_in_pauses_and_meets_loudness(sounds, tmp_path):
    report = build_mix(name="main", out_dir=str(tmp_path), total=12.0,
                       voice_pieces=[{"path": sounds["voice"], "in": 0.0, "length": 12.0, "at": 0.0}],
                       music=sounds["slow"], ambient=sounds["ambient"],
                       sfx=[{"path": sounds["fast"], "at": 6.0}], target_lufs=-15.0)
    assert report["within_target"], report
    assert abs(report["lufs"] + 15.0) <= 1.0 and report["true_peak_dbtp"] <= -1.0
    assert abs(report["mix_seconds"] - 12.0) <= 0.05
    assert 6.0 <= report["music"]["ducking_db"] <= 30.0, report["music"]
    pauses = report["ambient"]["pauses"]
    assert pauses and all(e - s >= 2.0 for s, e in pauses)
    # The ambient sound is in the pauses only: the effects stem is (near) silent while the voice speaks.
    effects = activity.frame_levels(activity.load(report["stems"]["effects"]))
    times = (np.arange(len(effects)) + 0.5) * activity.FRAME_SECONDS
    in_speech = effects[(times > 1.0) & (times < 2.5)]
    in_pause = effects[(times > 3.8) & (times < 5.5)]
    assert in_pause.mean() - in_speech.mean() > 20, (in_pause.mean(), in_speech.mean())


# ─── Agent 8: narration, transcripts, subtitles, translation ─────────────


def test_narration_goes_into_pauses_and_your_time_wins():
    dialogue = [(0.0, 10.0), (14.0, 30.0), (40.0, 50.0)]
    items = [{"file": "vo_01.wav", "length": 3.0}, {"file": "vo_02.wav", "length": 8.0}]
    placed, warnings = narration.place(items, dialogue, 60.0, {})
    assert placed[0]["at"] == pytest.approx(10.25) and placed[1]["at"] == pytest.approx(30.25)
    assert not warnings
    placed, _ = narration.place(items, dialogue, 60.0, {"vo_02.wav": 51.0})
    assert placed[1]["at"] == 51.0 and placed[1]["placement"] == "set by the owner"
    assert placed[1]["length"] == pytest.approx(8.0)
    placed, warnings = narration.place([{"file": "long.wav", "length": 20.0}], dialogue, 60.0, {})
    assert "over dialogue" in " ".join(warnings) or placed[0]["at"] >= 50


def test_srt_vtt_and_text_become_timed_phrases():
    srt = "1\n00:00:01,000 --> 00:00:03,500\nHello there.\n\n2\n00:00:04,000 --> 00:00:06,000\n<i>Second</i> line\n"
    assert transcripts.parse_timed(srt) == [{"start": 1.0, "end": 3.5, "text": "Hello there."},
                                            {"start": 4.0, "end": 6.0, "text": "Second line"}]
    vtt = "WEBVTT\n\n00:01.000 --> 00:02.250\nShort form\n"
    assert transcripts.parse_timed(vtt)[0] == {"start": 1.0, "end": 2.25, "text": "Short form"}
    with pytest.raises(ValueError):
        transcripts.parse_timed("not a subtitle file")
    with pytest.raises(ValueError):
        transcripts.parse_timed("1\n00:00:05,000 --> 00:00:02,000\nbackwards\n")
    sound = activity.Activity(10.0, -60, -10, 50, -35, [(1.0, 3.0), (6.0, 8.0)])
    phrases = transcripts.align_text("One two three. Four five six.", sound)
    assert len(phrases) == 2 and phrases[0]["start"] == 1.0 and phrases[1]["end"] == pytest.approx(8.0)
    assert all(any(s - 1e-6 <= p["start"] and p["end"] <= e + 1e-6 for s, e in sound.segments) for p in phrases)


def test_subtitles_follow_the_cut_and_the_rules():
    # A phrase at 12.4 s in a clip used from 10 s and placed at 31 s shows at 33.4 s.
    placed = subtitles.map_phrases([{"start": 12.4, "end": 14.0, "text": "Here"},
                                    {"start": 2.0, "end": 3.0, "text": "outside the part used"},
                                    {"start": 19.0, "end": 22.0, "text": "mostly outside"}], 10.0, 20.0, 31.0)
    assert placed == [{"start": pytest.approx(33.4), "end": pytest.approx(35.0), "text": "Here"}]
    long = " ".join(["word"] * 60)
    cues = subtitles.build_cues([{"start": 0.0, "end": 20.0, "text": long}, {"start": 20.05, "end": 20.3, "text": "Hi"}], 30.0)
    assert all(len(c["lines"]) <= 2 and all(len(line) <= 42 for line in c["lines"]) for c in cues)
    assert all(c["end"] - c["start"] <= 7.0 + 1e-6 for c in cues)
    assert all(b["start"] - a["end"] >= subtitles.GAP_SECONDS - 1e-6 for a, b in zip(cues, cues[1:]))
    assert cues[-1]["end"] - cues[-1]["start"] >= 0.3
    fast = subtitles.build_cues([{"start": 0.0, "end": 1.0, "text": "This is far too much text to read in one second"}], 5.0)
    assert any("characters a second" in p for p in subtitles.rule_problems(fast))


def test_subtitle_timing_is_checked_against_the_sound(tmp_path):
    cues = subtitles.build_cues([{"start": 1.0, "end": 3.0, "text": "First"}, {"start": 6.0, "end": 8.5, "text": "Second"}], 12.0)
    sound = [(1.05, 3.0), (6.1, 8.4)]
    assert subtitles.check_timing(cues, sound)["status"] == "PASS"
    late = [{**c, "start": c["start"] + 2.0, "end": c["end"] + 2.0} for c in cues]
    assert subtitles.check_timing(late, sound)["status"] == "FAIL"
    # Sentences with no pause between them are one stretch of sound: a cue starting inside it is in sync (no
    # made-up offset), and one starting just before a stretch is measured against that stretch's start.
    joined = subtitles.build_cues([{"start": 0.6, "end": 3.0, "text": "One"}, {"start": 3.2, "end": 6.0, "text": "Two"}], 9.0)
    check = subtitles.check_timing(joined, [(0.5, 6.1)])
    assert check["status"] == "PASS" and [r["offset_seconds"] for r in check["rows"]] == [-0.1, 0.0], check["rows"]
    assert [r["within_speech"] for r in check["rows"]] == [False, True]
    assert subtitles.check_timing(joined, [(0.5, 1.0)])["status"] == "FAIL", "a cue with no sound under it is not in sync"
    path = subtitles.write_srt(cues, str(tmp_path / "x.srt"))
    again = transcripts.parse_timed(Path(path).read_text(encoding="utf-8"))
    assert [(p["start"], p["end"]) for p in again] == [(c["start"], c["end"]) for c in cues]
    assert Path(subtitles.write_vtt(cues, str(tmp_path / "x.vtt"))).read_text(encoding="utf-8").startswith("WEBVTT")


def test_translation_keeps_times_and_says_when_it_is_the_mock():
    from app.voice.translate import translate_lines

    cues = subtitles.build_cues([{"start": 1.0, "end": 3.0, "text": "Good morning"}], 5.0)
    result = translate_lines([c["text"] for c in cues], "ja")
    assert result["ok"] and result["mock"] and result["lines"] == ["[ja] Good morning"]
    done = subtitles.translated(cues, result["lines"])
    assert done[0]["start"] == cues[0]["start"] and done[0]["end"] == cues[0]["end"]
    assert subtitles.translated(cues, ["a", "b"]) == [], "a translation with the wrong number of lines is not used"


# ─── Agent 9: graphics and thumbnails ─────────────────────────────────────


def _edit_input(tmp_path, people=None, locations=None, rights=None):
    v1 = [{"source_file_id": "a" * 64, "file": "interview_camA.mp4", "in": 0.0, "out": 12.0, "start": 0.0, "seconds": 12.0,
           "role": "A-roll", "section": "s1"},
          {"source_file_id": "b" * 64, "file": "harbour.mp4", "in": 0.0, "out": 14.0, "start": 12.0, "seconds": 14.0,
           "role": "B-roll", "section": "s2"}]
    short = [dict(v1[0], out=8.0, seconds=8.0)]
    edit = {"clips": [{"source_file_id": "a" * 64, "camera": "CamA T1"}],
            "main": {"tracks": {"V1": v1, "V2": [], "A1": v1}},
            "short": {"tracks": {"V1": short, "V2": [], "A1": short}}}
    return {"project_root": str(tmp_path), "task_id": "t1",
            "brief": {"name": "Sendai Nature", "people": people or [], "locations": locations or []},
            "editing_plan": {"editing_blueprint": {"edit": edit}}, "rights_report": rights or []}


def test_graphics_are_drawn_timed_and_readable(tmp_path):
    from PIL import Image

    from app.graphics.cards import worst_contrast
    from app.graphics.plan import build_graphics

    data = _edit_input(tmp_path, people=[{"name": "Aiko Sato", "role": "Ranger", "match": "camA"}],
                       locations=[{"name": "Matsushima Bay", "lat": 38.37, "lon": 141.06, "section": "s2"}],
                       rights=[{"asset_ref": "/p/05_Stock_Media/music/song.mp3", "rights_state": "CLEARED_WITH_ATTRIBUTION",
                                "license_type": "CC-BY-4.0", "attribution_required": True}])
    drawn = build_graphics(data, str(tmp_path / "g"))
    kinds = [g["kind"] for g in drawn["graphics"]["main"]]
    assert kinds == ["title", "lower_third", "location", "end_card"], kinds
    third = drawn["graphics"]["main"][1]
    assert third["start"] == 1.0 and third["end"] <= 12.0 and "Aiko Sato" in third["text"]
    place = drawn["graphics"]["main"][2]
    assert place["start"] >= 12.0 and "38.3700° N" in place["text"]
    assert "song.mp3 — CC-BY-4.0" in drawn["credits"]
    assert drawn["graphics"]["main"][3]["credits"] == drawn["credits"]
    assert worst_contrast() >= 4.5 and drawn["checks"]["contrast_ok"]
    assert Image.open(third["png"]).size == (1920, 1080) and Image.open(third["png"]).mode == "RGBA"
    short_title = drawn["graphics"]["short"][0]
    assert Image.open(short_title["png"]).size == (1080, 1920)
    assert any("map" in step for step in drawn["manual_steps"])
    alpha = np.array(Image.open(third["png"]))[..., 3]
    assert alpha[: int(1080 * 0.5)].max() == 0, "a name caption stays in the lower part of the frame"
    none = build_graphics(_edit_input(tmp_path), str(tmp_path / "g2"))
    assert [g["kind"] for g in none["graphics"]["main"]] == ["title", "end_card"]
    assert any("add people" in n for n in none["notes"])


def test_thumbnails_come_from_real_frames_away_from_graphics(tmp_path):
    from PIL import Image

    from app.graphics.thumbnails import candidate_times, from_render

    video = _clip(tmp_path / "render.mp4", 24, video="testsrc2=size=1280x720:rate=24",
                  vf="drawbox=x=0:y=0:w=1280:h=720:color=black@0.0:t=fill")
    assert all(not (0.3 - 0.2 <= t <= 4.0 + 0.2) for t in candidate_times(24.0, [(0.3, 4.0)], [12.0]))
    assert all(abs(t - 12.0) >= 0.6 for t in candidate_times(24.0, [], [12.0]))
    made = from_render(video, 24.0, ["SENDAI", "The hook", "Thumb"], str(tmp_path / "t"), "sendai", [(0.3, 4.0)], [12.0])
    thumbs = made["thumbnails"]
    assert len(thumbs) == 3 and made["candidates"] > 10
    for thumb in thumbs:
        assert Image.open(thumb["file_path"]).size == (1280, 720)
        assert os.path.getsize(thumb["file_path"]) <= 2 * 1024 * 1024
        assert thumb["source_seconds"] > 4.2
        checks = thumb["checks"]
        assert checks["contrast_behind_text"] >= 4.5 or (checks["panel_added"] and checks["contrast_with_panel"] >= 4.5)
    times = sorted(t["source_seconds"] for t in thumbs)
    assert all(b - a >= 3.0 for a, b in zip(times, times[1:]))


# ─── End to end: the audio step, the render, the Finish page ─────────────


def _project_with_sound(db, tmp_path, target=20):
    from app.tests.test_core_defects import _drain, _project_with_clips

    root = tmp_path / "p"
    raw = root / "02_Raw_Footage"
    raw.mkdir(parents=True)
    talk = _raw_wav(tmp_path / "talk.wav", _bursts(14, [(0.5, 4.0), (6.0, 10.0), (11.0, 13.5)], noise=0.01))
    interview = _clip(raw / "interview.mp4", 14, audio=talk, tags=_tags("CamA", "2026-05-01T10:00:00Z"))
    harbour = _clip(raw / "harbour.mp4", 8, video="mandelbrot=size=640x360:rate=30", tags=_tags("CamA", "2026-05-01T12:00:00Z"))
    street = _clip(raw / "street.mp4", 8, video="smptehdbars=size=640x360:rate=30", tags=_tags("CamA", "2026-05-01T11:00:00Z"))
    # The interview's transcript sits beside it.
    (raw / "interview.srt").write_text(
        "1\n00:00:00,500 --> 00:00:04,000\nWe come to the bay every morning.\n\n"
        "2\n00:00:06,000 --> 00:00:10,000\nThe tide decides what we see.\n\n"
        "3\n00:00:11,000 --> 00:00:13,500\nIt is never the same.\n", encoding="utf-8")
    music_dir = root / "05_Stock_Media" / "music"
    music_dir.mkdir(parents=True)
    music = _clicks(music_dir / "calm_piano.wav", 70, seconds=8)
    project = _project_with_clips(db, root, [interview, harbour, street], name="Phase Eight", target_duration=target)
    brief = dict(project.brief or {})
    brief.update(people=[{"name": "Aiko Sato", "role": "Ranger", "match": "interview"}], subtitle_languages=["ja"],
                 burn_subtitles=["short"])
    project.brief = brief
    db.commit()
    _drain(db)
    return project, music


def test_audio_step_makes_mixes_and_subtitles_and_the_render_uses_them(db, tmp_path, client, owner_token, editor_token,
                                                                         viewer_token, monkeypatch):
    import app.sound.finish as finish_module
    from app.tests.test_core_defects import _decide, _drain, _latest

    asked = {}
    real = finish_module.transcript_for

    def spy(path, given, *args, use_whisper=True, **kwargs):
        asked[os.path.basename(path)] = use_whisper
        return real(path, given, *args, use_whisper=use_whisper, **kwargs)

    monkeypatch.setattr(finish_module, "transcript_for", spy)
    project, music = _project_with_sound(db, tmp_path)
    _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN)
    _drain(db)
    _decide(db, project.id, "color_grade", WorkflowStage.COLOR)
    _drain(db)
    audio_task = _latest(db, project.id, WorkflowStage.AUDIO)
    assert audio_task.output_id, audio_task.error
    audio = db.get(AgentOutput, audio_task.output_id).output_json
    assert set(audio["mixes"]) >= {"main", "short"}
    # Speech recognition is asked only for clips where speech was found: never for B-roll sound.
    assert asked.get("interview.mp4") is True and asked, asked
    assert not any(use for name, use in asked.items() if name in {"harbour.mp4", "street.mp4"}), asked
    for kind, mix in audio["mixes"].items():
        assert os.path.isfile(mix["mix_path"]) and mix["within_target"], (kind, mix)
    main_subs = audio["subtitles"]["main"]
    assert main_subs["cues"], "the transcript beside the interview gives the main cut subtitles"
    assert main_subs["timing"]["status"] in {"PASS", "WARN"}, main_subs["timing"]
    assert audio["subtitles"]["main"]["languages"]["ja"]["mock"] is True
    assert audio["subtitles"]["short"]["burn_cards"], "the short gets burned-in subtitles"
    assert "music" not in audio["sound_library"] or audio["sound_library"]["music"]["chosen"] in {None, "calm_piano.wav"}
    fusion = db.get(AgentOutput, _latest(db, project.id, WorkflowStage.FUSION).output_id).output_json
    assert [g["kind"] for g in fusion["graphics"]["main"]][:2] == ["title", "lower_third"]

    # The Finish page.
    page = client.get(f"/projects/{project.id}/finish", headers={"Authorization": f"Bearer {viewer_token[0]}"}).json()
    assert page["mixes"]["main"]["url"].startswith("/media/preview?") and page["subtitles"]["main"]["cues"]
    assert page["graphics"]["main"][0]["url"]
    srt = client.get(f"/projects/{project.id}/finish/subtitles/main", headers={"Authorization": f"Bearer {viewer_token[0]}"})
    assert srt.status_code == 200 and "-->" in srt.text and "attachment" in srt.headers["content-disposition"]
    assert client.get(f"/projects/{project.id}/finish/subtitles/main", params={"language": "fr"},
                      headers={"Authorization": f"Bearer {viewer_token[0]}"}).status_code == 404

    # Through the render: the main video carries the mix and the graphics.
    _decide(db, project.id, "audio_mix", WorkflowStage.AUDIO)
    _drain(db)
    _decide(db, project.id, "final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW)
    _drain(db)
    from app.render.dispatcher import render_kind

    renders = {render_kind(r): r for r in db.query(Render).filter(Render.project_id == project.id)}
    main = renders["main"]
    rendered = measure_loudness(main.file_path)
    assert abs(rendered.lufs - audio["mixes"]["main"]["lufs"]) <= 1.0
    third = next(g for g in fusion["graphics"]["main"] if g["kind"] == "lower_third")
    frame = tmp_path / "frame.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{(third['start'] + third['end']) / 2:.2f}", "-i", main.file_path,
                    "-frames:v", "1", str(frame)], check=True)
    from PIL import Image

    pixels = np.array(Image.open(frame).convert("RGB")).astype(int)
    card = np.array(Image.open(third["png"]))
    mask = card[..., 3] > 200
    assert np.abs(pixels[mask] - card[..., :3][mask]).mean() < 40, "the name caption is in the rendered picture"
    assert _latest(db, project.id, WorkflowStage.FINAL_RENDER_APPROVAL).status.value == "WAITING_APPROVAL"


def test_finish_settings_and_transcripts_are_editors_work_and_ai_voice_is_refused(db, tmp_path, client, owner_token,
                                                                                   editor_token, viewer_token):
    from app.tests.test_core_defects import _drain, _project_with_clips

    raw = tmp_path / "q" / "02_Raw_Footage"
    raw.mkdir(parents=True)
    talk = _wav(tmp_path / "t.wav", _speech_like(6))
    clip = _clip(raw / "talk.mp4", 6, audio=talk)
    project = _project_with_clips(db, tmp_path / "q", [clip], name="Finish Settings", target_duration=10)
    _drain(db)
    editor = {"Authorization": f"Bearer {editor_token[0]}"}
    viewer = {"Authorization": f"Bearer {viewer_token[0]}"}
    url = f"/projects/{project.id}/finish"
    assert client.put(f"{url}/settings", json={"music_mood": "calm"}, headers=viewer).status_code == 403
    assert client.put(f"{url}/settings", json={"voice_provider": "ai_voice"}, headers=editor).status_code == 422
    assert client.put(f"{url}/settings", json={"subtitle_languages": ["j a!"]}, headers=editor).status_code == 422
    assert client.put(f"{url}/settings", json={}, headers=editor).status_code == 422
    done = client.put(f"{url}/settings", json={"music_mood": "uplifting", "subtitle_languages": ["ja", "en"],
                                               "pronunciations": [{"word": "Matsushima", "say": "mat-SOO-shee-ma"}]},
                      headers=editor).json()
    assert done["settings"]["music_mood"] == "uplifting" and done["settings"]["subtitle_languages"] == ["ja", "en"]
    page = client.get(url, headers=viewer).json()
    sha = page["recordings"][0]["sha256"]
    bad = client.put(f"{url}/transcripts/{sha}", json={"format": "srt", "content": "nope"}, headers=editor)
    assert bad.status_code == 422
    assert client.put(f"{url}/transcripts/{'0' * 64}", json={"format": "text", "content": "x"}, headers=editor).status_code == 404
    ok = client.put(f"{url}/transcripts/{sha}", json={"format": "text", "content": "Hello from the bay."}, headers=editor)
    assert ok.status_code == 200 and ok.json()["transcript"]["format"] == "text"
    assert client.get(url, headers=viewer).json()["recordings"][0]["transcript"]["content"] == "Hello from the bay."
    assert client.delete(f"{url}/transcripts/{sha}", headers=editor).json()["transcript"] is None
    assert client.delete(f"{url}/transcripts/{sha}", headers=editor).status_code == 404


def test_ai_voice_sends_nothing_and_says_it_needs_approval(tmp_path):
    from app.sound.finish import _narration

    warnings: list = []
    report, placed = _narration({}, {"voice_provider": "ai_voice"}, {"a1": [], "total": 10.0}, {}, None, str(tmp_path), warnings)
    assert placed == [] and "needs your approval" in report["note"] and warnings


def test_resolve_gets_graphics_on_a_track_and_the_stems_with_camera_sound_off(tmp_path, stand_in):  # noqa: F811
    from app.resolve.conform import build_conform_plan

    resolve, adapter = stand_in
    graphic = tmp_path / "lower.png"
    from PIL import Image

    Image.new("RGBA", (1920, 1080), (0, 0, 0, 0)).save(graphic)
    stems = {}
    for name in ("voice", "music", "effects"):
        stems[name] = _raw_wav(tmp_path / f"main_{name}.wav", np.zeros(10 * RATE))
    title = tmp_path / "title.png"
    Image.new("RGBA", (1920, 1080), (0, 0, 0, 0)).save(title)
    data = {
        "fusion_plan": {"graphics": {"main": [{"png": str(title), "kind": "title", "start": 0.3, "end": 4.0},
                                              {"png": str(graphic), "kind": "lower_third", "start": 1.0, "end": 5.0}]},
                        "manual_steps": ["Fusion: map"]},
        "audio_plan": {"mixes": {"main": {"stems": stems, "seconds": 10.0}},
                       "subtitles": {"main": {"files": {"original": {"srt": str(tmp_path / "main.srt")}}}},
                       "audio_editing_plan": {"processed_audio_files": [{"source_path": "x", "processed_path": "y"}]}},
    }
    plan = build_conform_plan(data, "P", None)
    commands = {s.command: s.payload for s in plan.steps}
    assert "place_audio" not in commands, "the stems replace the per-clip cleaned audio"
    assert [g["kind"] for g in commands["place_graphics"]["graphics"]] == ["lower_third"], "the title stays a Text+ title"
    assert len(commands["place_mix"]["stems"]) == 3
    assert any("Import > Subtitle" in m for m in plan.manual_steps) and "Fusion: map" in plan.manual_steps

    clip = tmp_path / "c.mp4"
    _clip(clip, 12, audio=_raw_wav(tmp_path / "tone.wav", 0.3 * np.sin(2 * np.pi * 300 * np.arange(12 * RATE) / RATE)))
    base = {"project_name": "Finish", "expected_project_name": "Finish", "name": "Finish"}
    assert adapter.execute("f1", "create_project", {**base, "settings": {"timelineFrameRate": "30"}}).ok
    made = adapter.execute("f2", "create_timeline_from_clips", {**base, "timeline_name": "fin_tl", "clip_paths": [str(clip)]})
    assert made.ok, made.error
    timeline = resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
    base = {**base, "timeline_name": "fin_tl"}
    for n in range(2):  # safe to repeat
        placed = adapter.execute(f"g{n}", "place_graphics", {**base, **commands["place_graphics"]})
        assert placed.ok, placed.error
        mixed = adapter.execute(f"m{n}", "place_mix", {**base, **commands["place_mix"]})
        assert mixed.ok, mixed.error
    assert mixed.value["camera_sound_switched_off"]
    assert timeline.GetTrackCount("video") == 2 and len(timeline.GetItemListInTrack("video", 2)) == 1
    item = timeline.GetItemListInTrack("video", 2)[0]
    assert item.GetStart() == timeline.GetStartFrame() + 30 and item.GetDuration() == 120
    assert timeline.GetTrackCount("audio") == 4, "one track for each stem, none added the second time"


def test_pronunciation_list_shows_where_each_word_is_heard():
    from app.sound.finish import _pronunciation

    cues = subtitles.build_cues([{"start": 2.0, "end": 4.0, "text": "We sail to Matsushima at dawn."},
                                 {"start": 9.0, "end": 11.0, "text": "matsushima is quiet now."}], 20.0)
    review = _pronunciation({"pronunciations": [{"word": "Matsushima", "say": "mat-SOO-shee-ma"}, {"word": ""},
                                                {"word": "Zuiganji", "say": "zoo-ee-GAHN-jee"}],
                             "narration_script": "First Zuiganji.\n\nThen the bay."}, cues)
    words = {w["word"]: w for w in review["words"]}
    assert set(words) == {"Matsushima", "Zuiganji"}
    assert words["Matsushima"]["heard_at_seconds"] == [2.0, 9.0] and words["Matsushima"]["say"] == "mat-SOO-shee-ma"
    assert words["Zuiganji"]["heard_at_seconds"] == [] and words["Zuiganji"]["in_script"] is True


def test_a_missing_transcript_is_a_warning_only_when_you_asked_for_subtitles():
    from app.sound.finish import report_missing_transcripts
    from app.workflow.modes import needs_owner_look

    for brief, is_warning in (({}, False), ({"subtitle_languages": ["ja"]}, True), ({"burn_subtitles": []}, True),
                              ({"burn_subtitles": ["short"]}, True), ({"subtitle_languages": [" "]}, False)):
        warnings, notes = [], []
        report_missing_transcripts(["clip.mp4"], brief, warnings, notes)
        assert (len(warnings), len(notes)) == ((1, 0) if is_warning else (0, 1)), brief
        # A warning stops AUTO mode for the owner's look; a note does not.
        assert (needs_owner_look({"warnings": warnings}) is not None) is is_warning
    warnings, notes = [], []
    report_missing_transcripts([], {"subtitle_languages": ["ja"]}, warnings, notes)
    assert warnings == notes == []


def test_burned_subtitles_stay_inside_the_frame(tmp_path):
    from PIL import Image

    long = "We come down to the bay every morning before the boats go out to the islands."
    cues = subtitles.build_cues([{"start": 0.0, "end": 5.0, "text": long},
                                 {"start": 5.5, "end": 9.0, "text": "Mmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmm"}], 10.0)
    for width, height in ((1080, 1920), (1920, 1080), (640, 360)):
        cards = subtitles.render_cards(cues, width, height, str(tmp_path / f"{width}x{height}"), "cut")
        for card in cards:
            alpha = np.array(Image.open(card["png"]))[..., 3]
            columns = np.where(alpha.max(axis=0) > 0)[0]
            assert card["fits"], (width, height, card["lines"], card["font_size"])
            assert columns.min() >= int(width * 0.05) - 1 and columns.max() <= width - int(width * 0.05), \
                (width, height, columns.min(), columns.max())


def test_your_words_get_the_times_speech_recognition_heard():
    text = "We come to the bay every morning. Matsushima has two hundred islands. It is never the same."
    heard = [("We", 0.1, 0.3), ("come", 0.3, 0.5), ("to", 0.5, 0.6), ("the", 0.6, 0.7), ("bay", 0.7, 0.9),
             ("every", 0.9, 1.2), ("morning.", 1.2, 1.6), ("Matsuzima", 4.0, 4.6), ("has", 4.6, 4.8), ("200", 4.8, 5.3),
             ("islands.", 5.3, 5.9), ("It", 8.2, 8.3), ("is", 8.3, 8.4), ("never", 8.4, 8.7), ("the", 8.7, 8.8),
             ("same.", 8.8, 9.2)]
    words = [{"word": w, "start": s, "end": e} for w, s, e in heard]
    phrases, missing = transcripts.align_to_words(text, words)
    assert missing == 0
    # Your words are kept (not the misheard name or the digits); the times are the heard words' times.
    assert [p["text"] for p in phrases] == ["We come to the bay every morning.", "Matsushima has two hundred islands.",
                                            "It is never the same."]
    assert [(p["start"], p["end"]) for p in phrases] == [(0.1, 1.6), (4.6, 5.9), (8.2, 9.2)]
    # A sentence nobody said gets no made-up time: it is counted as missing.
    _, missing = transcripts.align_to_words(text + " Fish swim deep.", words)
    assert missing == 1


@pytest.mark.whisper
def test_speech_recognition_times_your_text_on_a_real_voice(tmp_path):
    pytest.importorskip("faster_whisper")
    if not narration.system_voice_available():
        pytest.skip("no computer voice on this machine to make test speech")
    first, second = "The harbour wakes slowly.", "Fishing boats leave the quay one by one."
    a, b = str(tmp_path / "a.wav"), str(tmp_path / "b.wav")
    assert narration.draft_voice(first, a) is None and narration.draft_voice(second, b) is None
    gap = 2.5
    joined = str(tmp_path / "joined.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a, "-f", "lavfi", "-t", str(gap), "-i", "anullsrc=r=48000:cl=mono",
                    "-i", b, "-filter_complex", "[0:a]aformat=sample_rates=48000:channel_layouts=mono[x];"
                    "[2:a]aformat=sample_rates=48000:channel_layouts=mono[z];[x][1:a][z]concat=n=3:v=0:a=1", joined],
                   check=True)
    result = transcripts.transcript_for(joined, {"format": "text", "content": f"{first} {second}"}, use_whisper=True)
    assert result["timing"] == "your words; times from speech recognition", result
    one, two = result["phrases"]
    assert (one["text"], two["text"]) == (first, second)
    second_starts = sf.info(a).duration + gap
    sound = activity.analyse(joined)
    onset = min((s for s, _ in sound.segments if s >= second_starts - 0.5), key=lambda s: abs(s - second_starts))
    assert abs(two["start"] - onset) <= 0.3, (two, onset)
    assert one["end"] <= second_starts - 1.0, "the first sentence ends before the pause"
