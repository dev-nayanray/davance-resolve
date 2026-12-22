"""Agents 7 and 8 on the edit: the finished sound and the subtitles of every cut.

Called by the audio step (A06) once each clip is cleaned. For the main edit, the highlight
and the short it builds the mix (voice, narration, music, ambient, effects), the subtitles
(with translations) and, where asked, subtitle cards to burn into the picture. Every file is
new, in a folder of its own for this run; nothing earlier is replaced.
"""
from __future__ import annotations

import os
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import soundfile as sf

from app.media import activity
from app.media.audio import LOUDNESS_TARGETS
from app.media.audio_cleanup import cleanup_audio
from app.render.presets import get_preset
from app.editing.edit import A_ROLL
from app.sound import library
from app.sound.mix import build_mix
from app.voice import narration as voice
from app.voice import subtitles as subs
from app.voice.transcripts import transcript_for
from app.voice.translate import translate_lines

KIND_PRESETS = {"highlight": "highlight_16x9", "short": "shorts_9x16"}
DEFAULT_BURN = ("short",)


def _target(preset: str) -> float:
    low, high = LOUDNESS_TARGETS.get(preset, (-16.0, -14.0))
    return (low + high) / 2.0


def _cuts(editing_plan: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Each cut's sound events (A1) and its length, as the render will lay out the picture."""
    edit = (editing_plan.get("editing_blueprint") or {}).get("edit") or {}
    cuts: Dict[str, Dict[str, Any]] = {}
    for kind in ("main", "highlight", "short"):
        tracks = (edit.get(kind) or {}).get("tracks") or {}
        a1 = [e for e in tracks.get("A1") or [] if e.get("file_path")]
        if not a1:
            continue
        if kind == "main" and editing_plan.get("shots"):
            total = sum(float(s["out_point_seconds"]) - float(s["in_point_seconds"]) for s in editing_plan["shots"])
        else:
            total = sum(float(e["out"]) - float(e["in"]) for e in tracks.get("V1") or [])
        cuts[kind] = {"a1": a1, "total": round(total, 3), "v1": tracks.get("V1") or []}
    return cuts


def finish_sound(input_data: Dict[str, Any], processed: List[Dict[str, Any]], main_preset: str) -> Dict[str, Any]:
    brief = input_data.get("brief") or {}
    editing_plan = input_data.get("editing_plan") or {}
    cuts = _cuts(editing_plan)
    if not cuts:
        return {"warnings": ["there is no edit yet: no mix or subtitles were made"]}
    # Without a project folder (a direct call), work in the system's temporary folder, never the current one.
    root = input_data.get("project_root") or os.path.join(tempfile.gettempdir(), "davance_finish")
    run = f"task_{input_data.get('task_id') or 'manual'}"
    mix_dir = os.path.join(root, "06_AI_Assets", "mix", run)
    sub_dir = os.path.join(root, "06_AI_Assets", "subtitles", run)
    voice_dir = os.path.join(root, "06_AI_Assets", "voice", run)
    warnings: List[str] = []
    cleaned = {p["source_path"]: p["processed_path"] for p in processed if p.get("processed_path")}

    sounds: Dict[str, activity.Activity] = {}

    def sound_of(path: str) -> activity.Activity:
        if path not in sounds:
            sounds[path] = activity.analyse(path)
        return sounds[path]

    # Narration (main edit only).
    main = cuts.get("main")
    narration_report, placed = _narration(input_data, brief, main, cleaned, sound_of, voice_dir, warnings)

    # Music, ambient and effects from cleared files.
    rights = input_data.get("rights_report") or []
    cleared = library.cleared_sounds(rights)
    blocked = library.not_cleared(rights)
    if blocked:
        warnings.append(f"{len(blocked)} library sound(s) are not cleared and were not used: {', '.join(blocked[:5])}")
    music = library.choose_music(cleared["music"], brief)
    chosen_music = (music.get("chosen") or {}).get("path")
    ambient = cleared["ambient"][0]["path"] if cleared["ambient"] and brief.get("ambient", True) else None

    # Transcripts per recording (source time), once each.
    given = input_data.get("transcripts") or {}
    transcripts: Dict[str, Dict[str, Any]] = {}

    def phrases_of(path: str, sha: Optional[str], text: Optional[str] = None, speech: bool = True) -> List[Dict[str, Any]]:
        if path not in transcripts:
            supplied = given.get(sha or "") or ({"format": "text", "content": text} if text else None)
            # Speech recognition only where speech was found (A-roll) or for narration: on music or background
            # sound it invents words.
            transcripts[path] = transcript_for(path, supplied, use_whisper=bool(brief.get("transcription", True)) and speech,
                                               language=brief.get("language"))
            transcripts[path]["file"] = os.path.basename(path)
        return transcripts[path].get("phrases") or []

    languages = [str(x).strip() for x in brief.get("subtitle_languages") or [] if str(x).strip()]
    burn = set(brief.get("burn_subtitles") if brief.get("burn_subtitles") is not None else DEFAULT_BURN)
    mixes: Dict[str, Any] = {}
    subtitles: Dict[str, Any] = {}
    for kind, cut in cuts.items():
        preset = main_preset if kind == "main" else KIND_PRESETS[kind]
        total = cut["total"]
        pieces = [{"path": cleaned.get(e["file_path"], e["file_path"]), "in": float(e["in"]),
                   "length": float(e["out"]) - float(e["in"]), "at": float(e["start"])} for e in cut["a1"]]
        narr = placed if kind == "main" else []
        pieces += [{"path": n["cleaned_path"], "in": 0.0, "length": n["length"], "at": n["at"]} for n in narr]
        sfx = _section_effects(cut, cleared["sfx"], brief) if kind == "main" else []
        report = build_mix(name=kind, out_dir=mix_dir, total=total, voice_pieces=pieces, music=chosen_music,
                           ambient=ambient, sfx=sfx, target_lufs=_target(preset))
        report["preset"] = preset
        warnings += [f"{kind} mix: {w}" for w in report.get("warnings", [])]
        mixes[kind] = report

        # Subtitles through the cuts.
        mapped = []
        for event in cut["a1"]:
            mapped += subs.map_phrases(phrases_of(event["file_path"], event.get("source_file_id"),
                                                  speech=str(event.get("role") or "").startswith(A_ROLL)),
                                       float(event["in"]), float(event["out"]), float(event["start"]))
        for n in narr:
            mapped += subs.map_phrases(phrases_of(n["path"], n.get("sha256"), n.get("script")), 0.0, n["length"], n["at"])
        cues = subs.build_cues(mapped, total)
        speech = [tuple(s) for s in (report.get("voice") or {}).get("activity", {}).get("segments", [])]
        entry: Dict[str, Any] = {"cues": cues, "problems": subs.rule_problems(cues),
                                 "timing": subs.check_timing(cues, speech), "files": {}, "languages": {}}
        if cues:
            entry["files"]["original"] = {
                "srt": subs.write_srt(cues, os.path.join(sub_dir, f"{kind}.srt")),
                "vtt": subs.write_vtt(cues, os.path.join(sub_dir, f"{kind}.vtt")),
            }
            for language in languages:
                entry["languages"][language] = _translate(cues, language, sub_dir, kind, warnings)
            if kind in burn:
                size = get_preset(preset)
                entry["burn_cards"] = subs.render_cards(cues, size.width, size.height, os.path.join(sub_dir, f"{kind}_cards"), kind)
        if entry["timing"]["status"] in {"WARN", "FAIL"}:
            warnings.append(f"{kind} subtitles: {entry['timing']['in_sync']} of {entry['timing']['cues']} cues in sync with the sound")
        subtitles[kind] = entry

    notes: List[str] = []
    missing = sorted({t["file"] for t in transcripts.values() if not t.get("phrases")})
    report_missing_transcripts(missing, brief, warnings, notes)
    return {
        "mixes": mixes,
        "subtitles": subtitles,
        "transcripts": [{k: v for k, v in t.items() if k != "phrases"} | {"phrases": len(t.get("phrases") or [])}
                        for t in transcripts.values()],
        "narration": narration_report,
        "sound_library": {"music": {k: v for k, v in music.items() if k != "chosen"} | {
                              "chosen": (music.get("chosen") or {}).get("file")},
                          "ambient": os.path.basename(ambient) if ambient else None,
                          "sfx": [r["file"] for r in cleared["sfx"]], "not_cleared": blocked},
        "pronunciation_review": _pronunciation(brief, subtitles.get("main", {}).get("cues", [])),
        "music_path": chosen_music,
        "warnings": warnings,
        "notes": notes,
    }


def subtitles_asked_for(brief: Dict[str, Any]) -> bool:
    """True when the owner chose subtitle languages or which cuts get burned-in subtitles."""
    return any(str(x).strip() for x in brief.get("subtitle_languages") or []) or brief.get("burn_subtitles") is not None


def report_missing_transcripts(missing: List[str], brief: Dict[str, Any], warnings: List[str], notes: List[str]) -> None:
    """Recordings with no transcript have no subtitles. That is a problem (a warning, which stops AUTO mode) only when
    the owner asked for subtitles; otherwise it is a note for the owner."""
    if not missing:
        return
    text = f"no transcript for {len(missing)} recording(s), so no subtitles for them: {', '.join(missing[:5])}"
    (warnings if subtitles_asked_for(brief) else notes).append(text)


def _narration(input_data, brief, main, cleaned, sound_of, voice_dir, warnings) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    provider = str(brief.get("voice_provider") or voice.DEFAULT_PROVIDER)
    report: Dict[str, Any] = {"provider": provider, "placed": []}
    if provider not in voice.PROVIDERS:
        warnings.append(f"unknown voice choice {provider!r}; no narration")
        return report, []
    if provider == "ai_voice":
        report["note"] = "AI voice is a paid service and is not set up; it needs your approval. Nothing was sent."
        warnings.append(report["note"])
        return report, []
    if provider == "none" or main is None:
        return report, []
    script = voice.script_paragraphs(brief)
    items: List[Dict[str, Any]] = []
    if provider == "own_recording":
        found, problems = voice.recordings(input_data.get("media_inventory") or [], input_data.get("rights_report") or [])
        warnings.extend(problems)
        for i, rec in enumerate(found):
            # The script's paragraphs are the text of the recordings when there is one per recording.
            rec["script"] = script[i] if len(script) == len(found) else None
            items.append(rec)
        if not found:
            report["note"] = "no narration recording found (put it in 03_Audio/voiceover/)"
    else:  # system_draft
        if not script:
            report["note"] = "the draft voice needs a narration script in the brief"
        for i, paragraph in enumerate(script, start=1):
            out = os.path.join(voice_dir, f"draft_{i:02d}.wav")
            error = voice.draft_voice(paragraph, out)
            if error:
                warnings.append(f"draft voice: {error}")
                break
            items.append({"path": out, "file": os.path.basename(out), "sha256": None, "script": paragraph, "draft": True})
        if items:
            warnings.append("the narration is a draft computer voice: replace it with your recording before delivery")
    for item in items:
        result = cleanup_audio(item["path"], os.path.join(voice_dir, f"clean_{item['file']}.wav"), target_lufs=-16.0)
        item["cleaned_path"] = item["path"] if result.error else result.output_path
        item["cleanup"] = result.report()
        item["length"] = round(sf.info(item["cleaned_path"]).duration, 3)
    dialogue = []
    for event in main["a1"]:
        sound = sound_of(cleaned.get(event["file_path"], event["file_path"]))
        dialogue += subs.map_phrases([{"start": s, "end": e, "text": ""} for s, e in sound.segments],
                                     float(event["in"]), float(event["out"]), float(event["start"]))
    spans = [(d["start"], d["end"]) for d in dialogue]
    placed, problems = voice.place(items, spans, main["total"], brief.get("narration_times") or {})
    warnings.extend(problems)
    report["placed"] = [{k: v for k, v in p.items() if k in {"file", "at", "length", "placement", "draft", "cleanup"}}
                        for p in placed]
    report["dialogue_seconds"] = round(sum(e - s for s, e in spans), 2)
    return report, placed


def _section_effects(cut: Dict[str, Any], sfx: List[Dict[str, Any]], brief: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A cleared effect at each change of section, only when the brief asks for it."""
    if not sfx or not brief.get("sfx_at_sections"):
        return []
    points, last = [], None
    for event in cut["v1"]:
        if last is not None and event.get("section") != last:
            points.append({"path": sfx[len(points) % len(sfx)]["path"], "at": float(event["start"]),
                           "reason": f"section {event.get('section')} starts"})
        last = event.get("section")
    return points


def _translate(cues: List[Dict[str, Any]], language: str, sub_dir: str, kind: str, warnings: List[str]) -> Dict[str, Any]:
    result = translate_lines([c["text"] for c in cues], language)
    if not result["ok"]:
        warnings.append(f"{kind} subtitles in {language}: translation failed ({result['error']})")
        return {"ok": False, "provider": result.get("provider"), "error": result["error"]}
    done = subs.translated(cues, result["lines"])
    if result.get("mock"):
        warnings.append(f"{kind} subtitles in {language}: mock provider, so this is not a real translation")
    return {
        "ok": True, "provider": result["provider"], "mock": result.get("mock", False),
        "problems": subs.rule_problems(done), "cues": done,
        "srt": subs.write_srt(done, os.path.join(sub_dir, f"{kind}.{language}.srt")),
        "vtt": subs.write_vtt(done, os.path.join(sub_dir, f"{kind}.{language}.vtt")),
    }


def _pronunciation(brief: Dict[str, Any], cues: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The owner's pronunciation list, with where each word is heard, for the narrator and the review."""
    rows = []
    script = " ".join(voice.script_paragraphs(brief)).lower()
    for entry in brief.get("pronunciations") or []:
        word = str((entry or {}).get("word") or "").strip()
        if not word:
            continue
        rows.append({"word": word, "say": entry.get("say") or "", "note": entry.get("note") or "",
                     "heard_at_seconds": [round(t, 2) for t in subs.find_mentions(cues, word)],
                     "in_script": word.lower() in script})
    return {"words": rows, "how_to_review": "listen at each time and confirm the word is said as written"}
