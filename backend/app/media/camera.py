"""Camera picture profiles: is this footage log, HDR or standard Rec.709?

Read from the file's own metadata only (ffprobe): the transfer characteristic
the encoder wrote, and the make/model/gamma text cameras leave in the tags.
Many cameras do not write their log curve into the file, so "unknown" is a
real and frequent answer; it is never guessed from how dark the picture is.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# Log curves: (pattern in the metadata text, profile name, LUT that converts it to Rec.709 or None if not in the allow-list)
LOG_CURVES = [
    (re.compile(r"\bs[-_ ]?log[-_ ]?3\b", re.I), "Sony S-Log3", "Sony-SLog3"),
    (re.compile(r"\bs[-_]log[-_ ]?2\b|\bslog2\b", re.I), "Sony S-Log2", "Rec709-Log"),
    (re.compile(r"\blog[-_]?c[34]?\b", re.I), "ARRI LogC", "Alexa-LogC"),
    (re.compile(r"\bc[-_]log[-_ ]?[23]?\b", re.I), "Canon C-Log", "Rec709-Log"),
    (re.compile(r"\bv[-_]log(?:[-_ ]?l)?\b", re.I), "Panasonic V-Log", "Rec709-Log"),
    (re.compile(r"\bf[-_]log[-_ ]?2?\b", re.I), "Fujifilm F-Log", "Rec709-Log"),
    (re.compile(r"\bn[-_]log\b", re.I), "Nikon N-Log", "Rec709-Log"),
    (re.compile(r"\b(?:bmd|blackmagic)[ _-]?film\b", re.I), "Blackmagic Film", "Rec709-Log"),
    (re.compile(r"\bapple[ _-]?log\b", re.I), "Apple Log", "Rec709-Log"),
]
LOG_CONVERSION_LUTS = {"Rec709-Log", "Sony-SLog3", "Alexa-LogC"}
STANDARD_TRANSFERS = {"bt709", "smpte170m", "bt470bg", "bt470m", "iec61966-2-1", "bt2020-10", "bt2020-12", "gamma22", "gamma28"}
HDR_TRANSFERS = {"arib-std-b67": "HDR (HLG)", "smpte2084": "HDR (PQ)"}
MAKE_KEYS = ("com.apple.quicktime.make", "make", "manufacturer", "com.android.manufacturer")
MODEL_KEYS = ("com.apple.quicktime.model", "model", "com.android.model")


def _tags(probe: Dict[str, Any]) -> Dict[str, str]:
    tags: Dict[str, str] = {}
    for source in [probe.get("format", {})] + list(probe.get("streams", [])):
        for key, value in (source.get("tags") or {}).items():
            tags.setdefault(str(key).lower(), str(value))
    return tags


def detect(probe: Dict[str, Any]) -> Dict[str, Any]:
    """The picture profile of one probed file, with the evidence and how sure it is."""
    video = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), {})
    tags = _tags(probe)
    make = next((tags[k] for k in MAKE_KEYS if tags.get(k)), None)
    model = next((tags[k] for k in MODEL_KEYS if tags.get(k)), None)
    camera = " ".join(v for v in (make, model) if v) or None
    transfer = (video.get("color_transfer") or "").lower() or None
    evidence: List[str] = []
    result: Dict[str, Any] = {
        "camera": camera, "profile": "unknown", "log": None, "hdr": False, "conversion_lut": None,
        "confidence": "unknown", "transfer": transfer, "evidence": evidence,
    }
    text = " ".join(f"{k}={v}" for k, v in tags.items() if k not in ("creation_time", "duration"))
    for pattern, name, lut in LOG_CURVES:
        match = pattern.search(text)
        if match:
            evidence.append(f"metadata says {match.group(0)!r}")
            result.update(profile=name, log=True, conversion_lut=lut, confidence="medium")
            return result
    if transfer in HDR_TRANSFERS:
        evidence.append(f"transfer characteristic {transfer}")
        result.update(profile=HDR_TRANSFERS[transfer], log=False, hdr=True, confidence="high")
        return result
    if transfer in STANDARD_TRANSFERS:
        evidence.append(f"transfer characteristic {transfer}")
        result.update(profile="Rec.709 (standard)", log=False, confidence="high")
        return result
    if camera:
        evidence.append(f"camera {camera}, but no picture profile in the file")
        result["confidence"] = "low"
    else:
        evidence.append("no camera or picture-profile information in the file")
    return result


def detect_file(file_path: str) -> Dict[str, Any]:
    from app.media.engine import MediaEngineError, _run_ffprobe

    try:
        return detect(_run_ffprobe(file_path))
    except (MediaEngineError, ValueError, OSError) as exc:
        return {"camera": None, "profile": "unknown", "log": None, "hdr": False, "conversion_lut": None,
                "confidence": "unknown", "transfer": None, "evidence": [f"could not read the file: {exc}"]}


def filter_luts(suggestions: List[str], profiles: List[Dict[str, Any]]) -> List[str]:
    """Keep log-conversion LUTs only for footage known to be in that log curve; add the right one if it is missing.

    Mixed footage gets no automatic log conversion: each clip needs its own, which is set per clip in Resolve.
    """
    known = [p for p in profiles if p.get("log") is not None]
    log_luts = {p["conversion_lut"] for p in known if p.get("log") and p.get("conversion_lut")}
    all_same_log = bool(known) and len(known) == len(profiles) and all(p["log"] for p in known) and len(log_luts) == 1
    wanted: Optional[str] = next(iter(log_luts)) if all_same_log else None
    kept = [lut for lut in suggestions if lut not in LOG_CONVERSION_LUTS or lut == wanted]
    if wanted and wanted not in kept:
        kept.insert(0, wanted)
    return kept[:3]


def _bit_depth(video: Dict[str, Any]) -> Optional[int]:
    raw = video.get("bits_per_raw_sample")
    if raw and str(raw).isdigit():
        return int(raw)
    match = re.search(r"p(9|10|12|14|16)(?:le|be)?$", video.get("pix_fmt") or "")
    if match:
        return int(match.group(1))
    return 8 if video.get("pix_fmt") else None


def _chroma(pix_fmt: str) -> Optional[str]:
    for pattern, name in (("444", "4:4:4"), ("422", "4:2:2"), ("420", "4:2:0"), ("411", "4:1:1"), ("gray", "monochrome")):
        if pattern in pix_fmt:
            return name
    return "4:4:4" if pix_fmt.startswith(("rgb", "bgr", "gbr")) else None


def _rotation(video: Dict[str, Any], tags: Dict[str, str]) -> Optional[int]:
    for side in video.get("side_data_list") or []:
        if "rotation" in side:
            return int(side["rotation"])
    if tags.get("rotate", "").lstrip("-").isdigit():
        return int(tags["rotate"])
    return None


def technical(probe: Dict[str, Any]) -> Dict[str, Any]:
    """Technical facts of the first video stream, each with where it came from; None when the file does not say."""
    video = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), {})
    tags = _tags(probe)
    pix_fmt = video.get("pix_fmt") or ""

    def field(value: Any, where: str) -> Dict[str, Any]:
        if value in (None, "", "unknown"):
            return {"value": None, "source": "ffprobe", "detail": f"{where}: not in the file"}
        return {"value": value, "source": "ffprobe", "detail": where}

    return {
        "codec": field(" ".join(v for v in (video.get("codec_name"), video.get("profile")) if v) or None, "video.codec_name, video.profile"),
        "bit_depth": field(_bit_depth(video), "video.bits_per_raw_sample or pix_fmt"),
        "chroma": field(_chroma(pix_fmt), f"video.pix_fmt={pix_fmt or '?'}"),
        "color_primaries": field(video.get("color_primaries"), "video.color_primaries"),
        "color_transfer": field(video.get("color_transfer"), "video.color_transfer"),
        "color_space": field(video.get("color_space"), "video.color_space"),
        "color_range": field(video.get("color_range"), "video.color_range"),
        "timecode": field(tags.get("timecode"), "tags.timecode"),
        "recorded_at": field(tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time"), "tags.creation_time"),
        "rotation": field(_rotation(video, tags), "video.side_data rotation or tags.rotate"),
    }


def describe_file(file_path: str) -> Dict[str, Any]:
    """Camera, picture profile and technical facts of one file (Agent 2)."""
    from app.media.engine import MediaEngineError, _run_ffprobe

    try:
        probe = _run_ffprobe(file_path)
    except (MediaEngineError, ValueError, OSError) as exc:
        return {"camera": None, "profile": "unknown", "log": None, "hdr": False, "conversion_lut": None,
                "confidence": "unknown", "transfer": None, "evidence": [f"could not read the file: {exc}"], "technical": {}}
    return {**detect(probe), "technical": technical(probe)}
