"""Build the finished sound of one cut: voice, music ducked under the voice, ambient sound, effects.

Everything is placed in timeline time from the edit, so the mix lines up with the picture:
  voice   — each clip's (cleaned) sound for the stretch the edit uses, at its place on the timeline,
            plus the narration;
  music   — one cleared track under the whole cut, looped if short, set below the voice and
            ducked further while anyone speaks (ffmpeg sidechaincompress keyed by the voice);
  effects — cleared ambient sound in the pauses of two seconds or more, and cleared effects
            at the points given.
The three stems are written as files (for Fairlight) and summed; the sum is brought to the
preset's loudness and checked: integrated loudness within 1 LU of the target and true peak
at or below -1 dBTP. How much the music actually ducks is measured on the music stem.
"""
from __future__ import annotations

import os
import subprocess
from typing import Any, Dict, List, Optional

from app.media import activity

MIX_TIMEOUT_SECONDS = 60 * 60
MUSIC_BELOW_VOICE_LU = 8.0     # the bed between sentences
AMBIENT_BELOW_VOICE_LU = 16.0
SFX_BELOW_VOICE_LU = 4.0
AMBIENT_SHORTEST_GAP = 2.0
RAMP_SECONDS = 0.5
TRUE_PEAK_LIMIT = -1.0
LOUDNESS_TOLERANCE_LU = 1.0
STEREO = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


def _ffmpeg(args: List[str]) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], capture_output=True, text=True, check=True,
                   timeout=MIX_TIMEOUT_SECONDS)


def has_audio(path: str) -> bool:
    from app.media.engine import _run_ffprobe

    try:
        return any(s.get("codec_type") == "audio" for s in _run_ffprobe(path).get("streams", []))
    except Exception:  # noqa: BLE001
        return False


def _lufs(path: str) -> Optional[float]:
    from app.media.audio import measure_loudness

    value = measure_loudness(path).lufs
    return value if value is not None else None


def _silence(total: float, out: str) -> str:
    _ffmpeg(["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=48000:cl=stereo", "-c:a", "pcm_f32le", out])
    return out


def _place(pieces: List[Dict[str, Any]], total: float, out: str) -> str:
    """Lay sound pieces {path, in, length, at, gain_db} on a silent track of `total` seconds."""
    if not pieces:
        return _silence(total, out)
    args: List[str] = []
    chains: List[str] = []
    for i, piece in enumerate(pieces):
        if piece.get("loop"):
            args += ["-stream_loop", "-1"]
        args += ["-ss", f"{piece.get('in', 0.0):.3f}", "-t", f"{piece['length']:.3f}", "-i", piece["path"]]
        delay = int(round(piece["at"] * 1000))
        chains.append(
            f"[{i}:a:0]{STEREO},atrim=0:{piece['length']:.3f},asetpts=PTS-STARTPTS,"
            f"volume={piece.get('gain_db', 0.0):.2f}dB,adelay={delay}|{delay}[p{i}]"
        )
    labels = "".join(f"[p{i}]" for i in range(len(pieces)))
    mixed = f"{labels}amix=inputs={len(pieces)}:duration=longest:normalize=0" if len(pieces) > 1 else f"{labels}anull"
    chains.append(f"{mixed},apad=whole_dur={total:.3f},atrim=0:{total:.3f}[out]")
    _ffmpeg([*args, "-filter_complex", ";".join(chains), "-map", "[out]", "-c:a", "pcm_f32le", out])
    return out


def _window_expression(windows: List[tuple]) -> str:
    """1 inside the windows (with short ramps in and out), 0 elsewhere."""
    terms = [f"max(0,min(1,min((t-{a:.3f})/{RAMP_SECONDS},({b:.3f}-t)/{RAMP_SECONDS})))" for a, b in windows]
    return "+".join(terms) if terms else "0"


def _level_inside(levels, segments: List[tuple], inside: bool) -> Optional[float]:
    import numpy as np

    times = (np.arange(len(levels)) + 0.5) * activity.FRAME_SECONDS
    mask = np.zeros(len(levels), dtype=bool)
    for s, e in segments:
        mask |= (times >= s + 0.3) & (times <= e - 0.1)  # skip the compressor's attack
    chosen = levels[mask if inside else ~mask]
    chosen = chosen[chosen > activity.SILENT_DB + 1]
    if len(chosen) == 0:
        return None
    # Mean power in dB.
    return float(10 * np.log10(np.mean(10 ** (chosen / 10))))


def build_mix(
    *,
    name: str,
    out_dir: str,
    total: float,
    voice_pieces: List[Dict[str, Any]],
    music: Optional[str] = None,
    ambient: Optional[str] = None,
    sfx: Optional[List[Dict[str, Any]]] = None,
    target_lufs: float = -15.0,
) -> Dict[str, Any]:
    """Write the stems and the finished mix for one cut; return what was done and measured."""
    import soundfile as sf

    from app.media.audio import measure_loudness

    os.makedirs(out_dir, exist_ok=True)
    stems = {key: os.path.join(out_dir, f"{name}_{key}.wav") for key in ("voice", "music", "effects")}
    report: Dict[str, Any] = {"seconds": round(total, 3), "stems": stems, "warnings": []}

    usable = [p for p in voice_pieces if p["length"] > 0 and has_audio(p["path"])]
    _place(usable, total, stems["voice"])
    voice_lufs = _lufs(stems["voice"])
    voice = activity.analyse(stems["voice"])
    speech = voice.segments if voice_lufs is not None else []
    report["voice"] = {"pieces": len(usable), "lufs": voice_lufs, "activity": voice.to_dict()}
    reference = voice_lufs if voice_lufs is not None else target_lufs

    # Music: below the voice, ducked while it speaks.
    if music:
        music_lufs = _lufs(music)
        if music_lufs is None:
            report["warnings"].append(f"{os.path.basename(music)} has no measurable sound; no music used")
            _silence(total, stems["music"])
        else:
            gain = (reference - MUSIC_BELOW_VOICE_LU) - music_lufs
            fade_out = max(0.0, total - 2.0)
            chain = (f"[0:a:0]{STEREO},atrim=0:{total:.3f},asetpts=PTS-STARTPTS,volume={gain:.2f}dB,"
                     f"afade=t=in:d=1,afade=t=out:st={fade_out:.3f}:d=2[bed]")
            if speech:
                chain += (f";[1:a:0]{STEREO}[key];[bed][key]sidechaincompress=threshold=0.03:ratio=5:attack=60:"
                          f"release=600:level_sc=4[out]")
                inputs = ["-stream_loop", "-1", "-i", music, "-i", stems["voice"]]
            else:
                chain += ";[bed]anull[out]"
                inputs = ["-stream_loop", "-1", "-i", music]
            _ffmpeg([*inputs, "-filter_complex", chain, "-map", "[out]", "-t", f"{total:.3f}", "-c:a", "pcm_f32le",
                     stems["music"]])
            levels = activity.frame_levels(activity.load(stems["music"]))
            under, between = _level_inside(levels, speech, True), _level_inside(levels, speech, False)
            report["music"] = {
                "file": os.path.basename(music), "measured_lufs": music_lufs, "gain_db": round(gain, 2),
                "below_voice_lu": MUSIC_BELOW_VOICE_LU,
                "level_under_voice_db": None if under is None else round(under, 1),
                "level_between_db": None if between is None else round(between, 1),
                "ducking_db": None if under is None or between is None else round(between - under, 1),
                "source": "measured on the music stem",
            }
    else:
        _silence(total, stems["music"])

    # Effects: ambient sound in the pauses, effects at their points.
    effect_pieces: List[Dict[str, Any]] = []
    if ambient:
        ambient_lufs = _lufs(ambient)
        pauses = activity.gaps(speech, total, AMBIENT_SHORTEST_GAP)
        if ambient_lufs is not None and pauses:
            gain = (reference - AMBIENT_BELOW_VOICE_LU) - ambient_lufs
            effect_pieces.append({"path": ambient, "in": 0.0, "length": total, "at": 0.0, "loop": True,
                                  "gain_db": gain, "windows": pauses})
            report["ambient"] = {"file": os.path.basename(ambient), "pauses": [list(p) for p in pauses],
                                 "gain_db": round(gain, 2)}
    placed_sfx = []
    for item in sfx or []:
        sfx_lufs = _lufs(item["path"])
        if sfx_lufs is None or not (0 <= item["at"] < total):
            continue
        import soundfile as _sf

        length = min(_sf.info(item["path"]).duration, total - item["at"])
        gain = (reference - SFX_BELOW_VOICE_LU) - sfx_lufs
        effect_pieces.append({"path": item["path"], "in": 0.0, "length": length, "at": item["at"], "gain_db": gain})
        placed_sfx.append({"file": os.path.basename(item["path"]), "at": round(item["at"], 3), "gain_db": round(gain, 2),
                           "reason": item.get("reason", "")})
    report["sfx"] = placed_sfx
    _effects(effect_pieces, total, stems["effects"])

    # Sum, then bring to the target and check.
    raw = os.path.join(out_dir, f"{name}_sum.wav")
    _ffmpeg(["-i", stems["voice"], "-i", stems["music"], "-i", stems["effects"], "-filter_complex",
             "[0:a][1:a][2:a]amix=inputs=3:duration=first:normalize=0[out]", "-map", "[out]", "-c:a", "pcm_f32le", raw])
    mix_path = os.path.join(out_dir, f"{name}_mix.wav")
    summed = _lufs(raw)
    if summed is None:
        os.replace(raw, mix_path)
        report["warnings"].append("the mix has no measurable sound")
        report.update(mix_path=mix_path, lufs=None, true_peak_dbtp=None, within_target=False)
        return report
    gain = target_lufs - summed
    _ffmpeg(["-i", raw, "-af", f"volume={gain:.2f}dB,alimiter=limit=0.84:level=disabled:attack=1:release=50",
             "-ar", "48000", "-c:a", "pcm_s24le", mix_path])
    os.remove(raw)
    final = measure_loudness(mix_path)
    seconds = sf.info(mix_path).duration
    within = (final.lufs is not None and abs(final.lufs - target_lufs) <= LOUDNESS_TOLERANCE_LU
              and final.true_peak_dbtp is not None and final.true_peak_dbtp <= TRUE_PEAK_LIMIT)
    report.update(
        mix_path=mix_path, target_lufs=target_lufs, lufs=final.lufs, true_peak_dbtp=final.true_peak_dbtp,
        mix_seconds=round(seconds, 3), within_target=bool(within), source="pyloudnorm on the finished mix",
    )
    if abs(seconds - total) > 0.05:
        report["warnings"].append(f"the mix is {seconds:.2f} s long, the cut {total:.2f} s")
    if not within:
        report["warnings"].append(
            f"the mix measures {final.lufs} LUFS / {final.true_peak_dbtp} dBTP; target {target_lufs:g} LUFS, peak <= -1 dBTP"
        )
    return report


def _effects(pieces: List[Dict[str, Any]], total: float, out: str) -> None:
    if not pieces:
        _silence(total, out)
        return
    args: List[str] = []
    chains: List[str] = []
    for i, piece in enumerate(pieces):
        if piece.get("loop"):
            args += ["-stream_loop", "-1"]
        args += ["-i", piece["path"]]
        delay = int(round(piece["at"] * 1000))
        gate = f",volume='{_window_expression(piece['windows'])}':eval=frame" if piece.get("windows") else ""
        chains.append(f"[{i}:a:0]{STEREO},atrim=0:{piece['length']:.3f},asetpts=PTS-STARTPTS,"
                      f"volume={piece['gain_db']:.2f}dB,adelay={delay}|{delay}{gate}[e{i}]")
    labels = "".join(f"[e{i}]" for i in range(len(pieces)))
    mixed = f"{labels}amix=inputs={len(pieces)}:duration=longest:normalize=0" if len(pieces) > 1 else f"{labels}anull"
    chains.append(f"{mixed},apad=whole_dur={total:.3f},atrim=0:{total:.3f}[out]")
    _ffmpeg([*args, "-filter_complex", ";".join(chains), "-map", "[out]", "-c:a", "pcm_f32le", out])
