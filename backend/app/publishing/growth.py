"""Agent 11's audience report: estimates read from the cut, not measurements of viewers.

What it looks at is measured (shot lengths, where words are said, the shot scores of Agent 3), but what it says about
viewers is a rule of thumb, so every item is labelled "estimate". No analytics account is connected, so how a video
performs and how people engage are "not available": nothing is guessed.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.editing.edit import A_ROLL
from app.publishing.chapters import timecode

QUIET_OPENING = 8.0      # seconds before the first words that may lose viewers
SAME_PICTURE = 8.0       # one picture held longer than this
NO_WORDS = 6.0           # a gap in speech longer than this, between words
TALK_WITHOUT_CUTAWAY = 20.0
SHORT_RANGE = (15.0, 60.0)
ESTIMATE = "estimate"
NOT_CONNECTED = {"available": False, "why": "no analytics account is connected, so nothing is measured or guessed"}


def _main(editing_plan: Dict[str, Any]) -> Dict[str, Any]:
    return ((editing_plan.get("editing_blueprint") or {}).get("edit") or {})


def _picture_changes(v1: List[Dict[str, Any]], v2: List[Dict[str, Any]], total: float) -> List[float]:
    points = {0.0, total}
    for event in v1 + v2:
        points.add(round(float(event["start"]), 3))
        points.add(round(float(event["start"]) + float(event["seconds"]), 3))
    return sorted(p for p in points if 0 <= p <= total)


def _hits(text: str, words: List[str]) -> int:
    low = text.lower()
    return sum(1 for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low))


def _hook(v1, v2, cues, clips, words, total) -> Dict[str, Any]:
    first_words = float(cues[0]["start"]) if cues else None
    changes = [p for p in _picture_changes(v1, v2, total) if 0 < p < min(15.0, total)]
    opening = v1[0] if v1 else None
    score = clips.get(opening["source_file_id"], {}).get("score") if opening else None
    findings = []
    if first_words is None:
        findings.append({"what": "no words are said in the cut; the picture and sound carry the opening", "basis": ESTIMATE})
    elif first_words > QUIET_OPENING:
        findings.append({"what": f"the first words come at {timecode(first_words)}: an opening this quiet may lose "
                                 "viewers who decide in the first seconds", "at": first_words, "risk": True, "basis": ESTIMATE})
    else:
        findings.append({"what": f"the first words come at {first_words:.1f} s", "at": first_words, "basis": ESTIMATE})
    findings.append({"what": f"{len(changes)} picture change(s) in the first {min(15, int(total))} s", "basis": ESTIMATE})
    suggestion = None
    if cues and words:
        best = max(cues, key=lambda c: (_hits(c["text"], words), -float(c["start"])))
        if _hits(best["text"], words) and float(best["start"]) > 5.0:
            suggestion = {"line": best["text"], "at": float(best["start"]), "timecode": timecode(float(best["start"])),
                          "why": "it says the most of the project's keywords; it could open the video or the title card",
                          "basis": ESTIMATE}
    return {"first_words_at": first_words, "cuts_in_first_15s": len(changes),
            "opening_shot": {"file": opening.get("file"), "score": score} if opening else None,
            "findings": findings, "suggested_opening_line": suggestion}


def _retention(v1, v2, cues, total) -> List[Dict[str, Any]]:
    risks: List[Dict[str, Any]] = []
    points = _picture_changes(v1, v2, total)
    for a, b in zip(points, points[1:]):
        if b - a > SAME_PICTURE:
            risks.append({"kind": "long shot", "at": a, "timecode": timecode(a), "seconds": round(b - a, 1),
                          "what": f"the same picture for {b - a:.1f} s; a cutaway or a cut may hold attention",
                          "basis": ESTIMATE})
    for prev, nxt in zip(cues, cues[1:]):
        gap = float(nxt["start"]) - float(prev["end"])
        if gap > NO_WORDS:
            at = float(prev["end"])
            risks.append({"kind": "no words", "at": at, "timecode": timecode(at), "seconds": round(gap, 1),
                          "what": f"no one speaks for {gap:.1f} s (music or ambient sound may carry it)", "basis": ESTIMATE})
    # A-roll on screen with no cutaway over it.
    covered = [(float(e["start"]), float(e["start"]) + float(e["seconds"])) for e in v2]
    edges = []
    for event in v1:
        if event.get("role") != A_ROLL:
            continue
        start, end = float(event["start"]), float(event["start"]) + float(event["seconds"])
        cuts = sorted([start, end] + [p for s, e in covered for p in (s, e) if start < p < end])
        for a, b in zip(cuts, cuts[1:]):
            if any(s <= a and b <= e for s, e in covered):
                continue
            edges.append((a, b))
    runs: List[List[float]] = []
    for a, b in edges:
        if runs and abs(a - runs[-1][1]) < 0.05:
            runs[-1][1] = b  # the next A-roll shot follows straight on
        else:
            runs.append([a, b])
    risks.extend(_talk(a, b) for a, b in runs if b - a > TALK_WITHOUT_CUTAWAY)
    return sorted(risks, key=lambda r: r["at"])


def _talk(start: float, end: float) -> Dict[str, Any]:
    return {"kind": "talk without cutaway", "at": start, "timecode": timecode(start), "seconds": round(end - start, 1),
            "what": f"{end - start:.1f} s of someone talking with no cutaway; B-roll over part of it may help",
            "basis": ESTIMATE}


def _highlights(v1, clips) -> List[Dict[str, Any]]:
    scored = [(clips.get(e["source_file_id"], {}).get("score"), e) for e in v1]
    scored = [(s, e) for s, e in scored if s is not None]
    scored.sort(key=lambda x: -x[0])
    out: List[Dict[str, Any]] = []
    seen = set()
    for score, event in scored:
        if event["source_file_id"] in seen or len(out) == 3:
            continue  # one moment per clip, so the three are different
        seen.add(event["source_file_id"])
        start = float(event["start"])
        out.append({"at": start, "timecode": timecode(start), "seconds": float(event["seconds"]), "file": event.get("file"),
                    "score": score, "why": "the clip with one of the highest shot scores from Agent 3",
                    "basis": ESTIMATE})
    return out


def _shorts(cues, words) -> List[Dict[str, Any]]:
    ideas = []
    for i in range(len(cues)):
        best = None
        for j in range(i, len(cues)):
            start, end = float(cues[i]["start"]), float(cues[j]["end"])
            if end - start > SHORT_RANGE[1]:
                break
            if end - start >= SHORT_RANGE[0] and cues[j]["text"].rstrip().endswith((".", "!", "?")):
                best = j
        if best is None:
            continue
        lines = [c["text"] for c in cues[i:best + 1]]
        text = " ".join(t for k, t in enumerate(lines) if k == 0 or t != lines[k - 1])
        start, end = float(cues[i]["start"]), float(cues[best]["end"])
        ideas.append({"start": start, "end": end, "seconds": round(end - start, 1), "timecode": timecode(start),
                      "text": text, "keyword_hits": _hits(text, words),
                      "why": "whole sentences, 15–60 s, so it can stand alone as a short", "basis": ESTIMATE})
    ideas.sort(key=lambda x: (-x["keyword_hits"] / max(x["seconds"], 1), x["start"]))
    chosen: List[Dict[str, Any]] = []
    for idea in ideas:
        if all(idea["end"] <= c["start"] or idea["start"] >= c["end"] for c in chosen):
            chosen.append(idea)
        if len(chosen) == 3:
            break
    return sorted(chosen, key=lambda x: x["start"])


def audience_report(editing_plan: Dict[str, Any], cues: List[Dict[str, Any]], keywords: List[str],
                    duration: Optional[float]) -> Dict[str, Any]:
    edit = _main(editing_plan)
    main = edit.get("main") or {}
    tracks = main.get("tracks") or {}
    v1, v2 = list(tracks.get("V1") or []), list(tracks.get("V2") or [])
    total = float(duration or main.get("seconds") or sum(float(e["seconds"]) for e in v1) or 0.0)
    clips = {c["source_file_id"]: c for c in edit.get("clips") or [] if c.get("source_file_id")}
    words = [k.lower() for k in keywords]
    notes = []
    if not v1:
        notes.append("the edit has no main cut yet")
    if not cues:
        notes.append("no subtitles for the main cut, so the report cannot see where words are said")
    short = edit.get("short") or {}
    shorts = _shorts(cues, words)
    if short.get("seconds"):
        notes.append(f"the edit already makes a vertical short of {float(short['seconds']):.0f} s")
    return {
        "label": "Estimates read from the cut, not measurements of viewers",
        "length_seconds": round(total, 2),
        "hook": _hook(v1, v2, cues, clips, words, total) if v1 else None,
        "retention_risks": _retention(v1, v2, cues, total) if v1 else [],
        "highlights": _highlights(v1, clips),
        "shorts_ideas": shorts,
        "content_performance": dict(NOT_CONNECTED),
        "engagement": dict(NOT_CONNECTED),
        "notes": notes,
    }
