"""Keywords from the project's own words: its name, your title, the plan, the script, what is said, places and people.

Every keyword names where it was found. No keyword tool is connected, so search volume is unknown and is shown as
unknown: a number would be a guess presented as a measurement.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Tuple

STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being below between both but
by can could did do does doing down during each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself just let me more most my myself no nor not now of off on once only or
other our ours ourselves out over own same she should so some such than that the their theirs them themselves then there
these they this those through to too under until up very was we were what when where which while who whom why will with
would you your yours yourself yourselves one two three get got go goes going come comes came see seen make made take
every each many much way well like day today still yet ever really thing things part main closing opening hook video
phase project untitled tell story clearly using checked facts
""".split())

NO_VOLUME = {"value": None, "source": "unknown", "detail": "unknown: no keyword tool is connected, so no number is given"}
_WORD = re.compile(r"[^\W\d_][\w'’-]*", re.UNICODE)


def _words(text: str) -> List[str]:
    return [w.strip("'’-").lower() for w in _WORD.findall(text or "")]


def _texts(content: Dict[str, Any]) -> Iterable[Tuple[str, str, int]]:
    """(label, text, weight) for every piece of the project's own text."""
    for key, label, weight in (("name", "project name", 3), ("title", "your title", 3), ("goal", "plan goal", 2)):
        if content.get(key):
            yield label, str(content[key]), weight
    for line in content.get("script") or []:
        yield "script", line, 1
    for line in content.get("spoken") or []:
        yield "what is said", line, 1
    for line in content.get("research") or []:
        yield "research", line, 1


def find_keywords(content: Dict[str, Any], limit: int = 12) -> List[Dict[str, Any]]:
    """The project's strongest words and two-word phrases, places and people first."""
    found: Dict[str, Dict[str, Any]] = {}
    where: Dict[str, Counter] = defaultdict(Counter)

    # Names you gave are keywords as they are.
    for label, names in (("place", content.get("places") or []), ("person", content.get("people") or [])):
        for name in names:
            if name and name.lower() not in found:
                found[name.lower()] = {"keyword": name, "score": 100.0}
                where[name.lower()][label] += 1

    scores: Counter = Counter()
    for label, text, weight in _texts(content):
        words = _words(text)
        for word in words:
            if word not in STOPWORDS and len(word) > 2:
                scores[word] += weight
                where[word][label] += 1
        for a, b in zip(words, words[1:]):
            if a in STOPWORDS or b in STOPWORDS or len(a) < 3 or len(b) < 3:
                continue
            phrase = f"{a} {b}"
            scores[phrase] += weight * 1.5
            where[phrase][label] += 1

    # A phrase counts only if it is said more than once or comes from a name, title or goal.
    for phrase in [p for p in scores if " " in p]:
        labels = where[phrase]
        if sum(labels.values()) < 2 and not ({"project name", "your title", "plan goal"} & set(labels)):
            del scores[phrase]
    # A single word said only once, and found nowhere else, is too weak to be a keyword.
    strong = {"project name", "your title", "plan goal", "script", "research"}
    for word in [w for w in scores if " " not in w]:
        labels = where[word]
        if sum(labels.values()) < 2 and not (strong & set(labels)):
            del scores[word]
    # A single word inside a name already chosen adds nothing.
    taken = " ".join(found)
    for term, score in scores.most_common():
        if len(found) >= limit:
            break
        if term in found or (" " not in term and term in taken.split()):
            continue
        if " " not in term and any(term in p.split() for p in found if " " in p):
            continue
        found[term] = {"keyword": term, "score": float(score)}
        taken += " " + term

    rows = []
    for key, item in list(found.items())[:limit]:
        labels = where[key]
        rows.append({
            "keyword": item["keyword"],
            "search_volume": dict(NO_VOLUME),
            "intent": None,
            "found_in": [f"{label} ×{n}" if n > 1 else label for label, n in labels.most_common()],
        })
    return rows


def apply_keyword_changes(rows: List[Dict[str, Any]], add: List[str], remove: List[str]) -> List[Dict[str, Any]]:
    """Your keywords to add (marked as yours) and to leave out."""
    gone = {w.strip().lower() for w in remove if w.strip()}
    out = [r for r in rows if r["keyword"].lower() not in gone]
    have = {r["keyword"].lower() for r in out}
    for word in add:
        word = word.strip()
        if word and word.lower() not in have and word.lower() not in gone:
            out.append({"keyword": word, "search_volume": dict(NO_VOLUME), "intent": None, "found_in": ["you"]})
            have.add(word.lower())
    return out
