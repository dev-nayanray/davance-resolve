"""Subtitles in timeline time: built from what is said in each clip, through the edit's cuts.

A phrase at 12.4 s in a clip that the edit uses from 10 s, placed at 31 s on the timeline,
shows at 33.4 s. Phrases mostly outside the part of the clip the edit uses are left out;
words cannot be cut in half.

Rules (common broadcast and streaming practice):
  at most 2 lines of 42 characters; a cue lasts 1 to 7 seconds; 2 frames between cues;
  reading speed above 17 characters a second is reported.
Timing is checked against the finished voice track: each cue must start within 0.5 s of
sound and have sound for at least half of its time.
"""
from __future__ import annotations

import os
import textwrap
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from app.media import activity

MAX_LINE = 42
MAX_LINES = 2
MIN_SECONDS = 1.0
MAX_SECONDS = 7.0
GAP_SECONDS = 0.083
MAX_CPS = 17.0
SAFE_MARGIN = 0.05  # burned-in text stays 5 % inside each side of the frame
MIN_FONT_SHARE = 0.7  # never smaller than 70 % of the normal size; wrap again instead
KEEP_SHARE = 0.6
ONSET_TOLERANCE = 0.5
MEDIAN_TOLERANCE = 0.25
MIN_COVERED = 0.5


def wrap(text: str) -> List[str]:
    return textwrap.wrap(" ".join(text.split()), MAX_LINE) or [""]


def _split(text: str, start: float, end: float) -> List[Dict[str, Any]]:
    """One phrase as one or more cues of at most 2 lines and 7 seconds, time shared by length."""
    lines = wrap(text)
    groups = [lines[i:i + MAX_LINES] for i in range(0, len(lines), MAX_LINES)]
    pieces: List[str] = [" ".join(g) for g in groups]
    # Still too long in time: halve the pieces until each fits.
    while (end - start) * max(len(p) for p in pieces) / max(1, sum(len(p) for p in pieces)) > MAX_SECONDS:
        words = " ".join(pieces).split()
        count = len(pieces) * 2
        if count > len(words):
            break
        size = -(-len(words) // count)
        pieces = [" ".join(words[i:i + size]) for i in range(0, len(words), size)]
    total = sum(len(p) for p in pieces)
    cues, cursor = [], start
    for piece in pieces:
        length = (end - start) * len(piece) / total
        cues.append({"start": cursor, "end": cursor + length, "text": piece})
        cursor += length
    return cues


def map_phrases(phrases: List[Dict[str, Any]], clip_in: float, clip_out: float, at: float) -> List[Dict[str, Any]]:
    """The phrases inside [clip_in, clip_out] of a clip, moved to timeline time."""
    placed = []
    for phrase in phrases:
        s, e = float(phrase["start"]), float(phrase["end"])
        inside = max(0.0, min(e, clip_out) - max(s, clip_in))
        if e <= s or inside / (e - s) < KEEP_SHARE:
            continue
        s, e = max(s, clip_in), min(e, clip_out)
        placed.append({"start": at + s - clip_in, "end": at + e - clip_in, "text": phrase["text"]})
    return placed


def build_cues(placed: List[Dict[str, Any]], total: float) -> List[Dict[str, Any]]:
    """Timeline phrases into numbered cues that follow the rules above."""
    cues: List[Dict[str, Any]] = []
    for phrase in sorted(placed, key=lambda p: p["start"]):
        cues.extend(_split(phrase["text"], phrase["start"], phrase["end"]))
    cues.sort(key=lambda c: c["start"])
    for i, cue in enumerate(cues):
        following = cues[i + 1]["start"] if i + 1 < len(cues) else total
        if cue["end"] - cue["start"] < MIN_SECONDS:
            cue["end"] = min(cue["start"] + MIN_SECONDS, following - GAP_SECONDS, total)
        cue["end"] = min(cue["end"], following - GAP_SECONDS, total)
    out = []
    for cue in cues:
        if cue["end"] - cue["start"] < 0.3:
            continue
        lines = wrap(cue["text"])
        chars = len(cue["text"])
        out.append({
            "index": len(out) + 1, "start": round(cue["start"], 3), "end": round(cue["end"], 3),
            "text": cue["text"], "lines": lines,
            "cps": round(chars / (cue["end"] - cue["start"]), 1),
        })
    return out


def rule_problems(cues: List[Dict[str, Any]]) -> List[str]:
    problems = []
    for cue in cues:
        if len(cue["lines"]) > MAX_LINES:
            problems.append(f"cue {cue['index']} has {len(cue['lines'])} lines")
        if cue["cps"] > MAX_CPS:
            problems.append(f"cue {cue['index']} reads at {cue['cps']:g} characters a second (limit {MAX_CPS:g})")
        if cue["end"] - cue["start"] > MAX_SECONDS + 0.01:
            problems.append(f"cue {cue['index']} lasts {cue['end'] - cue['start']:.1f} s")
    return problems


def _clock(seconds: float, sep: str) -> str:
    ms = int(round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def write_srt(cues: List[Dict[str, Any]], path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for n, cue in enumerate(cues, start=1):
            handle.write(f"{n}\n{_clock(cue['start'], ',')} --> {_clock(cue['end'], ',')}\n" + "\n".join(cue["lines"]) + "\n\n")
    return path


def write_vtt(cues: List[Dict[str, Any]], path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("WEBVTT\n\n")
        for cue in cues:
            handle.write(f"{_clock(cue['start'], '.')} --> {_clock(cue['end'], '.')}\n" + "\n".join(cue["lines"]) + "\n\n")
    return path


def check_timing(cues: List[Dict[str, Any]], sound: List[Tuple[float, float]]) -> Dict[str, Any]:
    """Each cue against the measured sound of the finished voice track."""
    rows, offsets = [], []
    stretches = sorted(sound)
    for cue in cues:
        start = cue["start"]
        # The stretch of sound the cue starts in, or else the next one that starts before the cue ends.
        stretch = next(((s, e) for s, e in stretches if e > start and s < cue["end"]), None)
        within = stretch is not None and stretch[0] < start - ONSET_TOLERANCE
        if stretch is None:
            offset = None
        elif within:
            # Speech running on from before (sentences closer than a pause): there is no onset to measure, and
            # the cue starts while words are heard. Its coverage below still has to hold.
            offset = 0.0
        else:
            offset = round(stretch[0] - start, 3)
        length = cue["end"] - start
        covered = activity.overlap((start, cue["end"]), sound) / length if length > 0 else 0.0
        ok = offset is not None and abs(offset) <= ONSET_TOLERANCE and covered >= MIN_COVERED
        if offset is not None:
            offsets.append(abs(offset))
        rows.append({"index": cue["index"], "offset_seconds": offset, "covered": round(covered, 2), "ok": ok,
                     "within_speech": within})
    good = sum(r["ok"] for r in rows)
    middle = round(median(offsets), 3) if offsets else None
    if not rows:
        status = "NO_SUBTITLES"
    elif good == len(rows) and middle is not None and middle <= MEDIAN_TOLERANCE:
        status = "PASS"
    elif good >= 0.9 * len(rows):
        status = "WARN"
    else:
        status = "FAIL"
    return {"status": status, "cues": len(rows), "in_sync": good, "median_offset_seconds": middle,
            "rules": {"onset_within_seconds": ONSET_TOLERANCE, "median_within_seconds": MEDIAN_TOLERANCE,
                      "sound_for_at_least": MIN_COVERED},
            "rows": rows, "source": "measured: voice track of the finished mix"}


def render_cards(cues: List[Dict[str, Any]], width: int, height: int, out_dir: str, name: str) -> List[Dict[str, Any]]:
    """Each cue as a transparent PNG the size of the frame, for burning into the picture. Every line is measured
    as drawn and kept inside the safe area (5 % margins): the font is made smaller for that cue, and if it still
    does not fit the text is wrapped again by its measured width."""
    from PIL import Image, ImageDraw, ImageFont

    os.makedirs(out_dir, exist_ok=True)
    tall = height > width
    base = int((width * 0.058) if tall else (height * 0.045))
    safe_width = int(width * (1.0 - 2 * SAFE_MARGIN))
    measure = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    def line_width(text: str, font, stroke: int) -> int:
        box = measure.textbbox((0, 0), text, font=font, stroke_width=stroke)
        return box[2] - box[0]

    def rewrap(text: str, font, stroke: int) -> List[str]:
        lines: List[str] = []
        for word in text.split():
            if lines and line_width(f"{lines[-1]} {word}", font, stroke) <= safe_width:
                lines[-1] = f"{lines[-1]} {word}"
            else:
                lines.append(word)
        return lines or [""]

    cards = []
    for cue in cues:
        lines = list(cue["lines"])
        size = base
        while True:
            font, stroke = ImageFont.load_default(size=size), max(2, size // 12)
            if max(line_width(line, font, stroke) for line in lines) <= safe_width or size <= int(base * MIN_FONT_SHARE):
                break
            size -= max(1, base // 20)
        if max(line_width(line, font, stroke) for line in lines) > safe_width:
            lines = rewrap(" ".join(lines), font, stroke)
        # Only a single word wider than the safe area is left: make the font smaller until it fits.
        while max(line_width(line, font, stroke) for line in lines) > safe_width and size > 8:
            size -= 1
            font, stroke = ImageFont.load_default(size=size), max(2, size // 12)
        image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        line_height = int(size * 1.25)
        bottom = int(height * (0.70 if tall else 0.92))
        top = bottom - line_height * len(lines)
        widest = 0
        for i, line in enumerate(lines):
            drawn = line_width(line, font, stroke)
            widest = max(widest, drawn)
            draw.text(((width - drawn) // 2, top + i * line_height), line, font=font, fill=(255, 255, 255, 255),
                      stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
        path = os.path.join(out_dir, f"{name}_{cue['index']:04d}.png")
        image.save(path)
        cards.append({"png": path, "start": cue["start"], "end": cue["end"], "kind": "subtitle", "font_size": size,
                      "lines": lines, "fits": widest <= safe_width})
    return cards


def find_mentions(cues: List[Dict[str, Any]], word: str) -> List[float]:
    low = word.lower()
    return [cue["start"] for cue in cues if low in cue["text"].lower()]


def translated(cues: List[Dict[str, Any]], lines: Optional[List[str]]) -> List[Dict[str, Any]]:
    """The same cues and times with translated text (only when every cue has a translation)."""
    if not lines or len(lines) != len(cues):
        return []
    out = []
    for cue, text in zip(cues, lines):
        length = cue["end"] - cue["start"]
        out.append({**cue, "text": text, "lines": wrap(text), "cps": round(len(text) / length, 1) if length else 0.0})
    return out
