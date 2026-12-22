"""Agent 4: A-roll and B-roll, the main timeline, multi-camera groups, a highlight and a short.

Made by fixed rules from what is measured: speech in the sound (A-roll), Agent 3's score, the recording time and
camera (multi-camera), and Agent 1's sections and storyboard. The rules do not look at what a picture shows, so
they cannot tell whether a clip fits a storyboard panel's request; your tag on the Edit page can. Every choice
carries the reason it was made.

Times are seconds; frame-accurate values are made when the timeline is written (OTIO).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

A_ROLL, B_ROLL = "A-roll", "B-roll"
DISSOLVE_SECONDS = 0.5
CUTAWAY_SECONDS = 4.0
CUTAWAY_EVERY = 8.0          # one cutaway per this much A-roll
B_ROLL_SHOT = (3.0, 5.0)     # shortest, usual length of a B-roll shot on V1
ANGLE_SWITCH_SECONDS = 5.0   # multi-camera: a new angle may start this often
HIGHLIGHT_SECONDS = 120.0
HIGHLIGHT_SHOT = 6.0
SHORT_MAX_SECONDS = 60.0
SHORT_MIN_SECONDS = 15.0
SHORT_SHOT = 3.0
MIN_OVERLAP = 0.5            # multi-camera: share of the shorter clip recorded at the same time
TOLERANCE = 0.9              # a section filled to less than this share of its plan is "short"


@dataclass
class Clip:
    sha: str
    file: str
    path: str
    duration: float
    score: float
    role: str
    role_source: str
    start_limit: float = 0.0
    end_limit: float = 0.0
    recorded: Optional[datetime] = None
    camera: Optional[str] = None
    pinned: Optional[str] = None
    verdict: Optional[str] = None
    used: List[Tuple[float, float]] = field(default_factory=list)

    def free(self, length: float, prefer_middle: bool = False) -> Optional[Tuple[float, float]]:
        """The first stretch of `length` seconds not used yet (from the middle when asked), or None."""
        lo, hi = self.start_limit, self.end_limit
        if hi - lo < 0.5:
            return None
        length = min(length, hi - lo)
        starts = []
        if prefer_middle and hi - lo >= 3 * length:  # a short clip is not broken into scraps
            starts.append(lo + (hi - lo - length) / 2)
        elif prefer_middle and hi - lo >= length + 2 * DISSOLVE_SECONDS:
            starts.append(lo + DISSOLVE_SECONDS)  # leave media for a dissolve on either side
        starts += [lo + i * 0.5 for i in range(int((hi - lo - length) / 0.5) + 1)]
        for start in starts:
            end = start + length
            if all(end <= a + 1e-6 or start >= b - 1e-6 for a, b in self.used):
                return round(start, 3), round(end, 3)
        return None

    def take(self, length: float, prefer_middle: bool = False, shortest: float = 1.0) -> Optional[Tuple[float, float]]:
        found = self.free(length, prefer_middle)
        if found is None and length > shortest:
            # Whatever is left, if long enough to be a shot.
            for size in (length * 0.75, length * 0.5, shortest):
                if size >= shortest:
                    found = self.free(size, prefer_middle)
                if found:
                    break
        if found:
            self.used.append(found)
        return found


def _value(field_value: Any) -> Any:
    return field_value.get("value") if isinstance(field_value, dict) else field_value


def _recorded(item: Dict[str, Any]) -> Optional[datetime]:
    text = _value(((item.get("camera") or {}).get("technical") or {}).get("recorded_at"))
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def _camera_name(item: Dict[str, Any]) -> Optional[str]:
    camera = item.get("camera") or {}
    name = camera.get("camera")
    return str(_value(name)) if _value(name) else None


def build_clips(media: List[Dict[str, Any]], overrides: Dict[str, Dict[str, Any]]) -> Tuple[List[Clip], List[Dict[str, Any]]]:
    """Usable clips with their role. Returns (clips, left out by you)."""
    clips, left_out = [], []
    for item in media:
        sha = item.get("sha256") or ""
        name = os.path.basename(item.get("file_path") or "")
        change = overrides.get(sha) or {}
        if change.get("role") == "EXCLUDE":
            left_out.append({"source_file_id": sha, "file": name, "reason": "left out by you" + (f": {change['note']}" if change.get("note") else "")})
            continue
        duration = float(_value(item.get("duration_seconds")) or 0.0)
        speech = item.get("speech") or {}
        if change.get("role") in ("A_ROLL", "B_ROLL"):
            role, source = (A_ROLL if change["role"] == "A_ROLL" else B_ROLL), "your tag"
        elif speech.get("value"):
            role, source = A_ROLL, f"speech in the sound ({speech.get('detail')})"
        else:
            role, source = B_ROLL, f"no speech found ({speech.get('detail') or 'not measured'})"
        lo = float(change.get("in_seconds") or 0.0)
        hi = float(change.get("out_seconds") or duration)
        lo, hi = max(0.0, min(lo, duration)), max(0.0, min(hi, duration))
        if hi - lo < 0.5:
            lo, hi = 0.0, duration
        score = item.get("best_shot_score")
        clips.append(Clip(sha=sha, file=name, path=item.get("file_path") or "", duration=duration,
                          score=float(score) if score is not None else 0.5, role=role, role_source=source,
                          start_limit=lo, end_limit=hi, recorded=_recorded(item), camera=_camera_name(item),
                          pinned=change.get("panel"), verdict=(item.get("quality") or {}).get("verdict")))
    # Story order: when each clip was recorded, else the file name.
    clips.sort(key=lambda c: (c.recorded is None, c.recorded or datetime.min, c.file))
    return clips, left_out


def multicam_groups(clips: List[Clip]) -> List[List[Clip]]:
    """Clips recorded at the same time on different cameras (by recording time; not by sound)."""
    timed = [c for c in clips if c.recorded is not None and c.duration > 0]
    groups: List[List[Clip]] = []
    for clip in timed:
        start = clip.recorded.timestamp()
        for group in groups:
            def overlap(other: Clip) -> float:
                a0, a1 = start, start + clip.duration
                b0 = other.recorded.timestamp()
                b1 = b0 + other.duration
                return max(0.0, min(a1, b1) - max(a0, b0)) / max(0.1, min(clip.duration, other.duration))
            if any(overlap(o) >= MIN_OVERLAP and (clip.camera is None or o.camera is None or clip.camera != o.camera)
                   for o in group):
                group.append(clip)
                break
        else:
            groups.append([clip])
    return [g for g in groups if len(g) > 1]


def _event(clip: Clip, span: Tuple[float, float], start: float, section: str, role: str, **extra: Any) -> Dict[str, Any]:
    return {"source_file_id": clip.sha, "file": clip.file, "file_path": clip.path, "in": span[0], "out": span[1],
            "start": round(start, 3), "seconds": round(span[1] - span[0], 3), "role": role, "section": section, **extra}


class _Builder:
    def __init__(self, clips: List[Clip], groups: List[List[Clip]]):
        self.clips = clips
        self.groups = groups
        self.in_group = {c.sha: i for i, g in enumerate(groups) for c in g}
        self.v1: List[Dict[str, Any]] = []
        self.v2: List[Dict[str, Any]] = []
        self.cursor = 0.0
        self.b_turn = 0

    # A-roll units: a single A-roll clip, or a multi-camera group with at least one A-roll angle.
    def a_units(self) -> List[List[Clip]]:
        units, seen = [], set()
        for clip in self.clips:
            if clip.sha in seen:
                continue
            index = self.in_group.get(clip.sha)
            group = self.groups[index] if index is not None else [clip]
            if any(c.role == A_ROLL for c in group):
                units.append(group)
                seen.update(c.sha for c in group)
        return units

    def b_pool(self) -> List[Clip]:
        return [c for c in self.clips if c.role == B_ROLL and c.sha not in self.in_group]

    def place_v1(self, clip: Clip, length: float, section: str, role: str, prefer_middle: bool = False, **extra: Any) -> float:
        span = clip.take(length, prefer_middle)
        if span is None:
            return 0.0
        self.v1.append(_event(clip, span, self.cursor, section, role, **extra))
        self.cursor += span[1] - span[0]
        return span[1] - span[0]

    def next_b(self, section: str) -> Optional[Clip]:
        """The next B-roll clip with footage left: this section's own pinned clips first, then in turn."""
        pool = [c for c in self.b_pool() if c.pinned in (None, section) and c.free(1.0)]
        if not pool:
            return None
        own = [c for c in pool if c.pinned == section]
        if own:
            return own[0]
        clip = pool[self.b_turn % len(pool)]
        self.b_turn += 1
        return clip

    def a_roll(self, unit: List[Clip], seconds: float, section: str) -> float:
        """Place up to `seconds` of an A-roll unit on V1, switching angles in a multi-camera group."""
        placed = 0.0
        if len(unit) == 1:
            return self.place_v1(unit[0], seconds, section, A_ROLL)
        base = min(c.recorded.timestamp() for c in unit)
        group = self.in_group.get(unit[0].sha)
        current: Optional[Clip] = None
        while placed < seconds - 0.25:
            length = min(ANGLE_SWITCH_SECONDS, seconds - placed)
            # Real time of the next stretch: continue after what was used of the group so far.
            used_until = max([c.recorded.timestamp() - base + b for c in unit for _a, b in c.used] or [0.0])
            covering = [c for c in unit if c.recorded.timestamp() - base <= used_until + 0.01
                        and c.recorded.timestamp() - base + c.end_limit >= used_until + length - 0.01]
            if not covering:
                break
            # Cut to another angle at each switch point (that is the point of filming two); the best-scored first.
            others = [c for c in covering if c is not current]
            best = max(others or covering, key=lambda c: c.score)
            offset = best.recorded.timestamp() - base
            span = (round(used_until - offset, 3), round(used_until - offset + length, 3))
            for c in unit:  # the same moment is used up on every angle
                c.used.append((max(0.0, used_until - (c.recorded.timestamp() - base)),
                               used_until - (c.recorded.timestamp() - base) + length))
            self.v1.append(_event(best, span, self.cursor, section, A_ROLL, multicam_group=group,
                                  angle_reason="another angle recording at this moment (best-scored first)"))
            self.cursor += length
            placed += length
            current = best
        return placed

    def cutaways(self, section: str, start: float, end: float) -> None:
        at = start + 2.0
        while at + CUTAWAY_SECONDS <= end - 1.0:
            clip = self.next_b(section)
            if clip is None:
                return
            span = clip.take(CUTAWAY_SECONDS, prefer_middle=True, shortest=2.0)
            if span:
                self.v2.append(_event(clip, span, at, section, B_ROLL, cutaway=True))
            at += CUTAWAY_EVERY


def _sections(plan: Optional[Dict[str, Any]], total: float) -> List[Dict[str, Any]]:
    sections = ((plan or {}).get("script") or {}).get("sections") or []
    if sections:
        return [{"id": s["id"], "title": s["title"], "target": float(s.get("seconds") or 0.0)} for s in sections]
    return [{"id": "hook", "title": "Hook", "target": round(total * 0.1, 1)},
            {"id": "main", "title": "Main part", "target": round(total * 0.75, 1)},
            {"id": "closing", "title": "Closing", "target": round(total * 0.15, 1)}]


def _transitions(v1: List[Dict[str, Any]], clips: Dict[str, Clip]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """A dissolve where one section meets the next, when both clips have media to spare; a cut otherwise."""
    found, notes = [], []
    half = DISSOLVE_SECONDS / 2
    for before, after in zip(v1, v1[1:]):
        if before["section"] == after["section"]:
            continue
        tail = clips[before["source_file_id"]].duration - before["out"]
        head = after["in"]
        if tail >= half and head >= half:
            found.append({"at": after["start"], "kind": "dissolve", "seconds": DISSOLVE_SECONDS,
                          "between": [before["section"], after["section"]]})
        else:
            notes.append(f"cut, not a dissolve, between {before['section']} and {after['section']}: "
                         f"no spare media at the {'end of ' + before['file'] if tail < half else 'start of ' + after['file']}")
    return found, notes


def _audio(v1: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{**e, "role": e["role"] + " sound"} for e in v1]


def _picture_order(v1: List[Dict[str, Any]], v2: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What the viewer sees, in order: V1, with V2 cutaways laid over it (for rendering and grading lists)."""
    out = []
    for event in v1:
        pos, s, e = event["start"], event["start"], event["start"] + event["seconds"]
        overs = sorted((c for c in v2 if c["start"] < e - 1e-6 and c["start"] + c["seconds"] > s + 1e-6), key=lambda c: c["start"])
        for cut in overs:
            c0, c1 = max(s, cut["start"]), min(e, cut["start"] + cut["seconds"])
            if c0 > pos + 1e-6:
                out.append({**event, "in": round(event["in"] + pos - s, 3), "out": round(event["in"] + c0 - s, 3)})
            out.append({**cut, "in": round(cut["in"] + c0 - cut["start"], 3), "out": round(cut["in"] + c1 - cut["start"], 3)})
            pos = c1
        if e > pos + 1e-6:
            out.append({**event, "in": round(event["in"] + pos - s, 3), "out": event["out"]})
    shots = []
    for i, event in enumerate(out):
        shots.append({"shot_id": f"shot_{i + 1:03d}", "source_file_id": event["source_file_id"], "source_file_path": event["file_path"],
                      "in_point_seconds": event["in"], "out_point_seconds": event["out"], "role": event["role"],
                      "section": event["section"]})
    return shots


def _main(clips: List[Clip], groups: List[List[Clip]], sections: List[Dict[str, Any]]) -> Dict[str, Any]:
    build = _Builder(clips, groups)
    units = build.a_units()
    middle = [s for s in sections if s["id"] not in ("hook", "closing")]
    total_middle = sum(s["target"] for s in middle) or 1.0
    a_total = sum(sum(c.end_limit - c.start_limit for c in u[:1]) for u in units)
    unit_iter = iter(units)
    unit = next(unit_iter, None)
    # The closing shot is set aside first, so cutaways cannot use it up.
    closing = next((s for s in sections if s["id"] == "closing"), None)
    reserved: Optional[Tuple[Clip, Tuple[float, float], str]] = None
    if closing:
        pinned = [c for c in clips if c.pinned == "closing"]
        rest = [c for c in build.b_pool() if c.pinned is None]
        pool = pinned or (rest[-1:] if len(rest) >= 2 else [])
        if pool:
            span = pool[0].take(closing["target"], prefer_middle=True)
            if span:
                reserved = (pool[0], span, "pinned by you" if pinned else "last B-roll shot in recording order")
    for section in sections:
        start = build.cursor
        target = section["target"]
        sid = section["id"]
        if sid == "hook":
            pinned = [c for c in clips if c.pinned == "hook"]
            others = [c for c in build.b_pool() if c.pinned is None and not (reserved and c is reserved[0])]
            pool = pinned or sorted(others, key=lambda c: -c.score) or [c for c in build.b_pool() if c.pinned is None] or [c for u in units for c in u]
            if pool:
                build.place_v1(pool[0], target, sid, pool[0].role, prefer_middle=True,
                               reason="pinned by you" if pinned else "best-scored B-roll shot")
        elif sid == "closing":
            if reserved:
                clip, span, reason = reserved
                build.v1.append(_event(clip, span, build.cursor, sid, clip.role, reason=reason))
                build.cursor += span[1] - span[0]
            else:  # too few clips to set one aside: whatever footage is left
                rest = [c for c in clips if c.pinned in (None, "closing") and c.free(min(1.0, target))]
                if rest:
                    build.place_v1(rest[-1], target, sid, rest[-1].role, prefer_middle=True, reason="footage left over")
        else:
            # A-roll for this section's share of the plan; B-roll on V1 when there is no A-roll left.
            share = target if not units else min(target, a_total * section["target"] / total_middle + 0.01)
            while unit is not None and build.cursor - start < share - 0.25:
                got = build.a_roll(unit, share - (build.cursor - start), sid)
                if got < 0.25:
                    unit = next(unit_iter, None)
            while build.cursor - start < target - 0.25:
                clip = build.next_b(sid)
                if clip is None:
                    break
                build.place_v1(clip, min(B_ROLL_SHOT[1], target - (build.cursor - start)), sid, B_ROLL)
            a_events = [e for e in build.v1 if e["section"] == sid and e["role"] == A_ROLL]
            if a_events:
                build.cutaways(sid, a_events[0]["start"], a_events[-1]["start"] + a_events[-1]["seconds"])
        section["seconds"] = round(build.cursor - start, 3)
    by_sha = {c.sha: c for c in clips}
    transitions, notes = _transitions(build.v1, by_sha)
    return {"aspect": "16:9", "seconds": round(build.cursor, 3),
            "tracks": {"V1": build.v1, "V2": build.v2, "A1": _audio(build.v1)},
            "transitions": transitions, "notes": notes, "shots": _picture_order(build.v1, build.v2)}


def _reset(clips: List[Clip]) -> None:
    for clip in clips:
        clip.used = []


def _best_shots(clips: List[Clip], target: float, shot: float, label: str) -> Tuple[List[Dict[str, Any]], float]:
    """Best-scored kept clips, one shot each, then more of each, in recording order."""
    _reset(clips)
    ranked = sorted([c for c in clips if c.verdict in (None, "keep")], key=lambda c: -c.score) or sorted(clips, key=lambda c: -c.score)
    picks: List[Tuple[Clip, Tuple[float, float]]] = []
    total = 0.0
    for round_ in range(20):
        added = False
        for clip in ranked:
            if total >= target - 0.25:
                break
            span = clip.take(min(shot, target - total), prefer_middle=round_ == 0)
            if span:
                picks.append((clip, span))
                total += span[1] - span[0]
                added = True
        if not added or total >= target - 0.25:
            break
    order = {c.sha: i for i, c in enumerate(clips)}
    picks.sort(key=lambda p: (order[p[0].sha], p[1][0]))
    events, cursor = [], 0.0
    for clip, span in picks:
        events.append(_event(clip, span, cursor, label, clip.role))
        cursor += span[1] - span[0]
    return events, round(cursor, 3)


def _highlight(clips: List[Clip]) -> Dict[str, Any]:
    events, seconds = _best_shots(clips, HIGHLIGHT_SECONDS, HIGHLIGHT_SHOT, "highlight")
    note = None
    if seconds < HIGHLIGHT_SECONDS * TOLERANCE:
        note = (f"Only {seconds:.0f} s of usable footage: the highlight is {seconds:.0f} s instead of about "
                f"{HIGHLIGHT_SECONDS / 60:.0f} minutes. More kept clips would make it longer.")
    return {"aspect": "16:9", "target_seconds": HIGHLIGHT_SECONDS, "seconds": seconds,
            "tracks": {"V1": events, "V2": [], "A1": _audio(events)}, "transitions": [], "note": note,
            "rule": "best-scored kept shots, up to 6 s each, in recording order",
            "shots": _picture_order(events, [])}


def _short(clips: List[Clip]) -> Dict[str, Any]:
    events, seconds = _best_shots(clips, SHORT_MAX_SECONDS, SHORT_SHOT, "short")
    note = None
    if seconds < SHORT_MIN_SECONDS:
        note = f"Only {seconds:.0f} s of usable footage: too little for a short (at least {SHORT_MIN_SECONDS:.0f} s)."
        events, seconds = [], 0.0
    return {"aspect": "9:16", "target_seconds": SHORT_MAX_SECONDS, "seconds": seconds,
            "framing": "centre crop of the 16:9 picture (no smart reframing)",
            "tracks": {"V1": events, "V2": [], "A1": _audio(events)}, "transitions": [], "note": note,
            "rule": "best-scored kept shots, 3 s each, in recording order", "shots": _picture_order(events, [])}


def _missing(sections: List[Dict[str, Any]], plan: Optional[Dict[str, Any]], main: Dict[str, Any]) -> List[Dict[str, Any]]:
    panels = {p.get("section"): p for p in (plan or {}).get("storyboard") or []}
    missing = []
    for section in sections:
        events = [e for e in main["tracks"]["V1"] + main["tracks"]["V2"] if e["section"] == section["id"]]
        panel = panels.get(section["title"]) or {}
        if not events:
            missing.append({"section": section["id"], "title": section["title"], "needed_seconds": section["target"],
                            "have_seconds": 0.0, "shots_needed": panel.get("shots_needed") or [],
                            "reason": "no footage for this panel"})
        elif section["seconds"] < section["target"] * TOLERANCE:
            missing.append({"section": section["id"], "title": section["title"], "needed_seconds": section["target"],
                            "have_seconds": section["seconds"], "shots_needed": panel.get("shots_needed") or [],
                            "reason": f"{section['seconds']:.1f} s of {section['target']:.1f} s planned: footage ran out"})
    return missing


def build_edit(media: List[Dict[str, Any]], plan: Optional[Dict[str, Any]], overrides: Optional[Dict[str, Dict[str, Any]]] = None,
               target_seconds: Optional[float] = None) -> Dict[str, Any]:
    """The whole edit: roles, multi-camera groups, main timeline, highlight, short and missing shots."""
    overrides = overrides or {}
    clips, left_out = build_clips(media, overrides)
    total = float(target_seconds or ((plan or {}).get("direction") or {}).get("length_seconds") or 60.0)
    sections = _sections(plan, total)
    groups = multicam_groups(clips)
    main = _main(clips, groups, sections)
    used = {e["source_file_id"] for e in main["tracks"]["V1"] + main["tracks"]["V2"]}
    highlight = _highlight(clips)
    short = _short(clips)
    return {
        "made_by": "rules",
        "clips": [{"source_file_id": c.sha, "file": c.file, "role": c.role, "role_source": c.role_source,
                   "score": round(c.score, 3), "recorded_at": c.recorded.isoformat() if c.recorded else None,
                   "camera": c.camera, "pinned_to": c.pinned, "in_main_timeline": c.sha in used,
                   "range": [c.start_limit, c.end_limit]} for c in clips],
        "multicam": [{"group": i, "angles": [{"source_file_id": c.sha, "file": c.file, "camera": c.camera,
                                               "offset_seconds": round(c.recorded.timestamp() - min(x.recorded.timestamp() for x in g), 3)}
                                              for c in g],
                      "sync": "by recording time (as exact as the cameras' clocks); not by sound"} for i, g in enumerate(groups)],
        "sections": [{"id": s["id"], "title": s["title"], "target_seconds": s["target"], "seconds": s.get("seconds", 0.0)}
                     for s in sections],
        "main": main,
        "highlight": highlight,
        "short": short,
        "missing_shots": _missing(sections, plan, main),
        "left_out_by_you": left_out,
        "overrides_applied": sorted(overrides),
    }
