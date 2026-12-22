"""What is said in a recording, with times in the recording's own clock.

Sources, best first:
  1. a transcript the owner gave on the Finish page (SRT or WebVTT: times as given; plain text:
     times estimated from where the recording has sound);
  2. a subtitle or text file beside the recording with the same name (clip.srt, clip.vtt, clip.txt);
  3. faster-whisper, when the optional transcription extra is installed on this machine;
  4. nothing: the clip gets no subtitles and the report says so.
A phrase is {"start", "end", "text"}.
"""
from __future__ import annotations

import difflib
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from app.media import activity

MAX_PHRASE_CHARS = 84
_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})")


def _seconds(text: str) -> Optional[float]:
    match = _TIME.search(text)
    if not match:
        return None
    hours, minutes, seconds, fraction = match.groups()
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + int(fraction.ljust(3, "0")[:3]) / 1000


def parse_timed(content: str) -> List[Dict[str, Any]]:
    """SRT or WebVTT cues as phrases. Raises ValueError when there are none."""
    phrases: List[Dict[str, Any]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", content.replace("\ufeff", "").strip())
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing is None:
            continue
        left, right = lines[timing].split("-->", 1)
        start, end = _seconds(left), _seconds(right)
        text = " ".join(re.sub(r"<[^>]+>", "", line) for line in lines[timing + 1:]).strip()
        if start is None or end is None or end <= start or not text:
            raise ValueError(f"cue {len(phrases) + 1} has bad times or no text: {lines[timing]!r}")
        phrases.append({"start": round(start, 3), "end": round(end, 3), "text": text})
    if not phrases:
        raise ValueError("no cues found (expected lines like 00:00:01,000 --> 00:00:03,000)")
    return sorted(phrases, key=lambda p: p["start"])


def split_text(text: str) -> List[str]:
    """Sentences, and long sentences cut at commas or spaces, each at most MAX_PHRASE_CHARS."""
    out: List[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        sentence = sentence.strip()
        while len(sentence) > MAX_PHRASE_CHARS:
            cut = sentence.rfind(", ", 0, MAX_PHRASE_CHARS)
            cut = cut + 1 if cut > MAX_PHRASE_CHARS // 3 else sentence.rfind(" ", 0, MAX_PHRASE_CHARS)
            if cut <= 0:
                cut = MAX_PHRASE_CHARS
            out.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            out.append(sentence)
    return out


def align_text(text: str, sound: activity.Activity) -> List[Dict[str, Any]]:
    """Plain text spread over the stretches with sound, in proportion to its length."""
    chunks = split_text(text)
    segments = sound.segments or ([(0.0, sound.duration)] if sound.duration else [])
    speech = sum(e - s for s, e in segments)
    if not chunks or speech <= 0:
        return []
    total_chars = sum(len(c) for c in chunks)

    def at(offset: float, starting: bool) -> float:
        """Real time of a point `offset` seconds into the sound; a start at a stretch's end moves to the next."""
        for s, e in segments:
            if offset < e - s - 1e-9 or (not starting and offset <= e - s + 1e-9):
                return s + offset
            offset -= e - s
        return segments[-1][1]

    phrases, used = [], 0.0
    for chunk in chunks:
        length = speech * len(chunk) / total_chars
        start, end = at(used, True), at(used + length, False)
        # A phrase does not run across a pause: it ends where its stretch of sound ends.
        stretch_end = next((e for s, e in segments if s <= start + 1e-6 <= e), end)
        phrases.append({"start": round(start, 3), "end": round(min(end, stretch_end), 3), "text": chunk})
        used += length
    return [p for p in phrases if p["end"] > p["start"]]


def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def align_to_words(text: str, words: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Your text, with times taken from the words speech recognition heard. Your words are kept (recognition can
    mishear names and write numbers as digits); each phrase gets the times of its words that match a heard word.
    Returns the phrases and how many of them had no matching word (those are left out, for the caller to place)."""
    chunks = split_text(text)
    mine: List[Tuple[int, str]] = [(i, tok) for i, chunk in enumerate(chunks) for tok in _tokens(chunk)]
    heard: List[Tuple[int, str]] = [(j, tok) for j, w in enumerate(words) for tok in _tokens(w.get("word", ""))]
    matcher = difflib.SequenceMatcher(a=[t for _, t in mine], b=[t for _, t in heard], autojunk=False)
    times: Dict[int, List[Tuple[float, float]]] = {}
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            chunk_index = mine[block.a + k][0]
            word = words[heard[block.b + k][0]]
            times.setdefault(chunk_index, []).append((float(word["start"]), float(word["end"])))
    phrases, missing = [], 0
    for i, chunk in enumerate(chunks):
        found = times.get(i)
        if not found:
            missing += 1
            continue
        phrases.append({"start": round(min(s for s, _ in found), 3), "end": round(max(e for _, e in found), 3), "text": chunk})
    return phrases, missing


def _sidecar(path: str) -> Optional[Dict[str, str]]:
    stem = os.path.splitext(path)[0]
    for ext, kind in ((".srt", "srt"), (".vtt", "vtt"), (".txt", "text")):
        candidate = stem + ext
        if os.path.isfile(candidate):
            with open(candidate, encoding="utf-8", errors="replace") as handle:
                return {"format": kind, "content": handle.read(), "file": os.path.basename(candidate)}
    return None


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def _heard_words(path: str, language: Optional[str]) -> List[Dict[str, Any]]:
    from app.media.engine import transcribe_audio

    result = transcribe_audio(path, language=language)
    return [w for seg in result.get("segments") or [] for w in seg.get("words") or []]


def transcript_for(path: str, given: Optional[Dict[str, Any]], sound: Optional[activity.Activity] = None,
                   use_whisper: bool = True, language: Optional[str] = None) -> Dict[str, Any]:
    """The phrases of one recording and where they came from."""
    found, origin = given, "owner, Finish page"
    if not found:
        found, origin = _sidecar(path), "file beside the recording"
    if found:
        kind = found.get("format")
        try:
            if kind in {"srt", "vtt"}:
                return {"phrases": parse_timed(found["content"]), "source": f"{origin} ({kind})", "timing": "as given"}
            if use_whisper and whisper_available():
                heard = _heard_words(path, language)
                if heard:
                    phrases, missing = align_to_words(found["content"], heard)
                    if phrases and not missing:
                        return {"phrases": phrases, "source": f"{origin} (text)",
                                "timing": "your words; times from speech recognition"}
            sound = sound or activity.analyse(path)
            return {"phrases": align_text(found["content"], sound), "source": f"{origin} (text)",
                    "timing": "estimated from where the recording has sound"}
        except ValueError as exc:
            return {"phrases": [], "source": origin, "error": str(exc)}
    if use_whisper and whisper_available():
        from app.media.engine import transcribe_audio

        result = transcribe_audio(path, language=language)
        phrases = [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in result.get("segments") or [] if s.get("text")]
        return {"phrases": phrases, "source": f"faster-whisper ({result.get('model')}, on this machine)",
                "timing": "from speech recognition", "language": result.get("language")}
    return {"phrases": [], "source": None,
            "error": "no transcript: add one on the Finish page (speech recognition is not installed)"}
