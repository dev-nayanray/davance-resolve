"""The narration: the owner's own recording by default, placed where nobody is speaking.

Voice choices (brief "voice_provider"):
  own_recording — recordings in 03_Audio/voiceover/ (or named voiceover / narration);
  system_draft  — a free draft voice from the computer (macOS `say`, Windows speech), read from
                  the brief's narration script, only for timing the cut. It is marked as a draft
                  and must be replaced before delivery;
  none          — no narration;
  ai_voice      — a paid AI voice. Not set up: it needs the owner's approval and a provider key.
                  Nothing is sent anywhere.
Placement: the owner's times from the Finish page when given; otherwise each recording goes,
in name order, into the first pause in the dialogue long enough to hold it.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from app.media import activity
from app.sound.library import kind_of

PROVIDERS = ("own_recording", "system_draft", "none", "ai_voice")
DEFAULT_PROVIDER = "own_recording"
PAD_SECONDS = 0.25


def recordings(media: List[Dict[str, Any]], rights_report: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The owner's narration recordings (name order), and warnings for any that may not be used."""
    blocked = {r.get("asset_ref") for r in rights_report or [] if r.get("rights_state") == "BLOCKED"}
    found, warnings, seen = [], [], set()
    for item in media or []:
        path = item.get("file_path") or ""
        if kind_of(path) != "voiceover" or path in seen or item.get("duplicate_of"):
            continue
        seen.add(path)
        if path in blocked:
            warnings.append(f"narration {os.path.basename(path)} is BLOCKED in the rights report and is not used")
            continue
        if os.path.isfile(path):
            found.append({"path": path, "file": os.path.basename(path), "sha256": item.get("sha256")})
    return sorted(found, key=lambda r: r["file"].lower()), warnings


def script_paragraphs(brief: Dict[str, Any]) -> List[str]:
    script = brief.get("narration_script") or ""
    if isinstance(script, list):
        return [str(p).strip() for p in script if str(p).strip()]
    return [p.strip() for p in str(script).split("\n\n") if p.strip()]


def system_voice_available() -> Optional[str]:
    if platform.system() == "Darwin" and shutil.which("say"):
        return "macOS say"
    if platform.system() == "Windows" and shutil.which("powershell"):
        return "Windows speech"
    return None


def draft_voice(text: str, out_path: str) -> Optional[str]:
    """Read `text` with the computer's own voice into a 48 kHz WAV. Returns an error or None."""
    engine = system_voice_available()
    if engine is None:
        return "no system voice on this computer"
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="davance_voice_") as tmp:
        text_file = os.path.join(tmp, "text.txt")
        raw = os.path.join(tmp, "raw.aiff" if engine == "macOS say" else "raw.wav")
        with open(text_file, "w", encoding="utf-8") as handle:
            handle.write(text)
        if engine == "macOS say":
            cmd = ["say", "-f", text_file, "-o", raw]
        else:
            script = os.path.join(tmp, "speak.ps1")
            with open(script, "w", encoding="utf-8") as handle:
                handle.write(
                    "param($textFile, $outFile)\n"
                    "Add-Type -AssemblyName System.Speech\n"
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
                    "$s.SetOutputToWaveFile($outFile)\n"
                    "$s.Speak([IO.File]::ReadAllText($textFile))\n"
                    "$s.Dispose()\n"
                )
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, text_file, raw]
        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=300)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
                            out_path], capture_output=True, check=True, timeout=300)
        except (subprocess.SubprocessError, OSError) as exc:
            return f"the system voice failed: {exc!r}"[:200]
    return None


def place(items: List[Dict[str, Any]], dialogue: List[Tuple[float, float]], total: float,
          owner_times: Dict[str, float]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Timeline positions for the narration recordings (each item has path, file, length)."""
    placed, warnings, cursor = [], [], 0.0
    for item in items:
        length = item["length"]
        if item["file"] in owner_times:
            at, how = float(owner_times[item["file"]]), "set by the owner"
        else:
            room = [g for g in activity.gaps(dialogue, total, length + 2 * PAD_SECONDS) if g[1] - PAD_SECONDS > cursor]
            first = next((g for g in room if max(g[0], cursor) + length + PAD_SECONDS <= g[1]), None)
            if first is not None:
                at, how = max(first[0], cursor) + PAD_SECONDS, "in a pause in the dialogue"
            else:
                at, how = cursor, "after the previous narration (no pause long enough)"
                if activity.overlap((at, at + length), dialogue) > 0:
                    warnings.append(f"narration {item['file']} plays over dialogue from {at:.1f} s; "
                                    "set its time on the Finish page")
        if at >= total:
            warnings.append(f"narration {item['file']} starts after the end of the cut and is left out")
            continue
        if at + length > total:
            warnings.append(f"narration {item['file']} is cut short: it runs {at + length - total:.1f} s past the end")
            length = total - at
        placed.append({**item, "at": round(at, 3), "length": round(length, 3), "placement": how})
        cursor = at + length
    return placed, warnings
