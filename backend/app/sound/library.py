"""The project's sound files: which are music, ambient sound, effects or the owner's narration.

Music, ambient sound and effects are only ever used when the rights report has them
CLEARED or CLEARED_WITH_ATTRIBUTION. The kind comes from the folder or file name
(for example 05_Stock_Media/music/, .../ambient/, .../sfx/, 03_Audio/voiceover/).

Music is matched to the brief's mood on measured tempo and note density (librosa),
never on the file name. The owner can name a track instead (brief "music_track").
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff"}
CLEARED_STATES = {"CLEARED", "CLEARED_WITH_ATTRIBUTION"}
KINDS = {
    "voiceover": ("voiceover", "voice_over", "narration", "/vo/", "/vo_", "_vo."),
    "sfx": ("sfx", "sound_effect", "soundeffect", "/effects/", "foley"),
    "ambient": ("ambient", "ambience", "atmos", "roomtone", "room_tone", "wildtrack"),
    "music": ("music", "05_stock_media"),
}
# Tempo (beats a minute) and note onsets a second that suit each mood.
MOODS: Dict[str, Dict[str, tuple]] = {
    "calm": {"tempo": (55, 95), "onsets": (0.0, 1.8)},
    "uplifting": {"tempo": (95, 128), "onsets": (1.0, 3.5)},
    "energetic": {"tempo": (118, 190), "onsets": (2.5, 9.0)},
    "dramatic": {"tempo": (55, 110), "onsets": (0.5, 3.0)},
}
DEFAULT_MOOD = "calm"
ANALYSE_SECONDS = 60.0


def kind_of(path: str) -> Optional[str]:
    """music / ambient / sfx / voiceover, or None for anything that is not a sound file of the library."""
    low = "/" + path.replace("\\", "/").lower()
    if os.path.splitext(low)[1] not in AUDIO_EXTENSIONS:
        return None
    for kind, words in KINDS.items():
        if any(word in low for word in words):
            return kind
    return None


def cleared_sounds(rights_report: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """The cleared music, ambient and effects files, by kind (name order)."""
    found: Dict[str, List[Dict[str, Any]]] = {"music": [], "ambient": [], "sfx": []}
    for row in rights_report or []:
        ref = row.get("asset_ref") or ""
        kind = kind_of(ref)
        if kind in found and row.get("rights_state") in CLEARED_STATES and os.path.isfile(ref):
            found[kind].append({"path": ref, "file": os.path.basename(ref), "rights_state": row["rights_state"],
                                "license_type": row.get("license_type"),
                                "attribution_required": bool(row.get("attribution_required"))})
    for rows in found.values():
        rows.sort(key=lambda r: r["file"].lower())
    return found


def not_cleared(rights_report: List[Dict[str, Any]]) -> List[str]:
    """Library sounds that exist but may not be used (pending or blocked)."""
    return sorted(
        os.path.basename(row.get("asset_ref") or "")
        for row in rights_report or []
        if kind_of(row.get("asset_ref") or "") in {"music", "ambient", "sfx"}
        and row.get("rights_state") not in CLEARED_STATES
    )


def music_features(path: str) -> Dict[str, Any]:
    """Tempo and onset density of the first minute, measured with librosa."""
    try:
        import librosa
        import numpy as np

        samples, rate = librosa.load(path, sr=22050, mono=True, duration=ANALYSE_SECONDS)
        if len(samples) < rate:
            return {"error": "shorter than a second"}
        tempo, _ = librosa.beat.beat_track(y=samples, sr=rate)
        onsets = librosa.onset.onset_detect(y=samples, sr=rate)
        seconds = len(samples) / rate
        return {"tempo": round(float(np.atleast_1d(tempo)[0]), 1), "onsets_per_second": round(len(onsets) / seconds, 2),
                "seconds_analysed": round(seconds, 1), "source": "librosa"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not analyse: {exc!r}"[:200]}


def _distance(value: float, span: tuple) -> float:
    low, high = span
    if value < low:
        return (low - value) / max(low, 1e-6)
    if value > high:
        return (value - high) / max(high, 1e-6)
    return 0.0


def mood_distance(features: Dict[str, Any], mood: str) -> Optional[float]:
    if "tempo" not in features:
        return None
    target = MOODS.get(mood) or MOODS[DEFAULT_MOOD]
    return round(_distance(features["tempo"], target["tempo"]) + _distance(features["onsets_per_second"], target["onsets"]), 3)


def choose_music(candidates: List[Dict[str, Any]], brief: Dict[str, Any]) -> Dict[str, Any]:
    """The music bed: the owner's named track, else the cleared track closest to the brief's mood."""
    mood = str(brief.get("music_mood") or DEFAULT_MOOD).lower()
    if mood not in MOODS:
        mood = DEFAULT_MOOD
    if str(brief.get("music_track") or "").lower() == "none":
        return {"chosen": None, "mood": mood, "reason": "the brief asks for no music", "candidates": []}
    rows = []
    for item in candidates:
        features = music_features(item["path"])
        rows.append({**item, "features": features, "distance": mood_distance(features, mood)})
    named = str(brief.get("music_track") or "").strip().lower()
    if named:
        pick = next((r for r in rows if r["file"].lower() == named), None)
        if pick:
            return {"chosen": pick, "mood": mood, "reason": "named by the owner in the brief", "candidates": rows}
    usable = [r for r in rows if r["distance"] is not None]
    if not usable:
        return {"chosen": None, "mood": mood, "candidates": rows,
                "reason": "no cleared music" if not rows else "no cleared music track could be analysed"}
    pick = min(usable, key=lambda r: (r["distance"], r["file"].lower()))
    fits = "fits" if pick["distance"] == 0 else "is the closest to"
    return {"chosen": pick, "mood": mood, "candidates": rows,
            "reason": (f"{pick['file']} {fits} a {mood} mood: {pick['features']['tempo']:g} beats a minute, "
                       f"{pick['features']['onsets_per_second']:g} notes a second")}
