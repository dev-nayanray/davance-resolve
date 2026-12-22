"""Findings ("claims") of a research report, and the checks that plain code makes on them.

Every claim names the sources that support it and quotes their words. The checks:

  1. Quote check: each quote must appear, word for word, in the text stored for that source. A claim
     with no quote left is rejected and listed as such (this is what stops a made-up finding).
  2. Fact check: a FACT needs support from a usable source. Two or more independent publishers make it
     SUPPORTED, one makes it SINGLE_SOURCE, none makes it UNCERTAIN, and it is then never shown as a fact.
     A source marked QUESTIONABLE does not count; a source with no stored text counts only if a person
     marked it RELIABLE (its quotes cannot be checked).
  3. Kinds: FACT, INTERPRETATION (what scholars or the source conclude), LEGEND (tradition, myth,
     folklore) and DISPUTED (sources disagree) are kept apart.

Without a real AI provider, built-in rules pick the claims: relevant sentences of the sources, sorted
into the four kinds by their own wording. The report says so.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Literal, Optional, Set, Tuple

from pydantic import BaseModel, Field

KINDS = ("FACT", "INTERPRETATION", "LEGEND", "DISPUTED")
TOPICS = ("history", "location", "nature", "science", "general")
MIN_QUOTE_CHARS = 20
MAX_CLAIMS = 60
MAX_CLAIMS_PER_SOURCE = 15

_LEGEND = re.compile(r"\b(legend(s|ary)?|myths?|mythical|mythology|folklore|folk ?tales?|fables?|lore|according to (tradition|legend)|tradition (holds|says)|(is|are|was|were) said to)\b", re.I)
_DISPUTED = re.compile(r"\b(disputed?|debated?|controvers(y|ial)|contested|unclear whether|disagree(s|ment)?|conflicting|alleged(ly)?|unconfirmed|some historians|others (argue|say|claim)|is claimed|was claimed)\b", re.I)
_INTERPRETATION = re.compile(r"\b(believed?|suggests?|suggested|likely|probably|possibly|perhaps|may have|might have|interpret(ed|ation)|scholars|historians (argue|think|consider)|(is|are) considered|regarded as|seems?|appears? to|theory|hypothes[ie]s|estimated?)\b", re.I)

_TOPIC_WORDS = {
    "history": r"\b(1\d{3}|20\d{2}|centur(y|ies)|founded|era|period|dynasty|clan|war|battle|ancient|historic(al)?|reign|empire|castle|feudal|domain|shogun(ate)?|samurai|daimyo|restoration|built in|established)\b",
    "nature": r"\b(species|wildlife|birds?|fish|mammals?|insects?|forests?|trees?|plants?|flowers?|ecosystems?|habitat|wetlands?|rivers?|mountains?|national park|bloom|cherry|maple|deer|bears?|migrat(e|ion|ory))\b",
    "science": r"\b(earthquakes?|tsunami|magnitude|seismic|geolog(y|ical)|volcan(o|ic)|climate|temperature|rainfall|precipitation|tectonic|research(ers)?|scientists?|measured|per cent|percent|°c|km²|hectares?)\b",
    "location": r"\b(located|lies|situated|city|prefecture|region|district|capital|population|kilometres?|kilometers?|km|miles?|north|south|east|west|coast(al)?|bay|harbou?r|station|area of)\b",
}
_TOPIC_RE = {topic: re.compile(pattern, re.I) for topic, pattern in _TOPIC_WORDS.items()}
_STOP = set("""about above after again against also among another around because been before being below between
both could does doing during each from further have having here into itself just more most other over same should
some such than that their them then there these they this those through under until very were what when where which
while whom with would your what's tell know want video film documentary please give""".split())


class AIEvidence(BaseModel):
    source_id: int
    quote: str


class AIClaim(BaseModel):
    text: str
    kind: Literal["FACT", "INTERPRETATION", "LEGEND", "DISPUTED"]
    topic: Literal["history", "location", "nature", "science", "general"] = "general"
    confidence: Literal["high", "medium", "low"] = "medium"
    note: str = ""
    evidence: List[AIEvidence] = Field(default_factory=list)


class ResearchClaimsOutput(BaseModel):
    summary: str = ""
    claims: List[AIClaim] = Field(default_factory=list, max_length=MAX_CLAIMS)
    open_questions: List[str] = Field(default_factory=list)


# ─── text helpers ─────────────────────────────────────────────────────────


def normalize(text: str) -> str:
    """Lower case, one kind of quote mark and dash, single spaces: what a quote is compared on."""
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def sentences(text: str) -> List[str]:
    out = []
    for block in re.split(r"\n+", text or ""):
        block = block.strip()
        if not block or block.startswith("=") or not re.search(r"[.!?]$", block):
            continue  # headings and list fragments are not findings
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", block):
            sentence = sentence.strip()
            if 40 <= len(sentence) <= 400:
                out.append(sentence)
    return out


def keywords(*texts: str) -> Set[str]:
    words: Set[str] = set()
    for text in texts:
        for word in re.findall(r"[A-Za-z][A-Za-z'-]{3,}", text or ""):
            word = word.lower().strip("'-")
            if word not in _STOP:
                words.add(word[:-1] if word.endswith("s") and len(word) > 4 else word)
    return words


def _words(text: str) -> Set[str]:
    return {w[:-1] if w.endswith("s") and len(w) > 4 else w for w in re.findall(r"[a-z0-9']{3,}", normalize(text))}


def kind_of(sentence: str) -> str:
    if _LEGEND.search(sentence):
        return "LEGEND"
    if _DISPUTED.search(sentence):
        return "DISPUTED"
    if _INTERPRETATION.search(sentence):
        return "INTERPRETATION"
    return "FACT"


def topic_of(sentence: str) -> str:
    scores = {topic: len(pattern.findall(sentence)) for topic, pattern in _TOPIC_RE.items()}
    best = max(scores, key=lambda topic: scores[topic])
    return best if scores[best] else "general"


def publisher_key(source: Dict[str, Any]) -> str:
    """Two sources from the same publisher are not independent of each other."""
    return normalize(source.get("publisher") or source.get("name") or str(source["id"]))


# ─── built-in rules ───────────────────────────────────────────────────────


def rule_claims(brief: Dict[str, Any], sources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Relevant sentences of the sources as claims, merged where two sources say nearly the same thing."""
    wanted = keywords(brief.get("topic", ""), *(brief.get("questions") or []))
    focus = set(brief.get("focus") or [])
    picked: List[Dict[str, Any]] = []
    for source in sources:
        scored = []
        for position, sentence in enumerate(sentences(source.get("text") or "")):
            hits = len(_words(sentence) & wanted)
            topic = topic_of(sentence)
            if focus and topic not in focus and topic != "general":
                continue
            if wanted and not hits:
                continue
            scored.append((-hits, position, sentence, topic))
        for _, _, sentence, topic in sorted(scored)[:MAX_CLAIMS_PER_SOURCE]:
            picked.append({
                "text": sentence, "kind": kind_of(sentence), "topic": topic, "confidence": None, "note": "",
                "evidence": [{"source_id": source["id"], "quote": sentence}],
            })
    merged: List[Dict[str, Any]] = []
    for claim in picked:
        words = _words(claim["text"])
        for other in merged:
            other_words = _words(other["text"])
            overlap = len(words & other_words) / max(1, len(words | other_words))
            same_source = {e["source_id"] for e in other["evidence"]} & {e["source_id"] for e in claim["evidence"]}
            if overlap >= 0.6 and not same_source and other["kind"] == claim["kind"]:
                other["evidence"].extend(claim["evidence"])
                break
        else:
            merged.append(claim)
    return merged[:MAX_CLAIMS]


# ─── checks ───────────────────────────────────────────────────────────────


def check_claims(raw_claims: Iterable[Dict[str, Any]], sources: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Run the quote check and the fact check. Returns (claims, rejected)."""
    by_id = {source["id"]: source for source in sources}
    texts = {source["id"]: normalize(source.get("text") or "") for source in sources}
    claims: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for number, raw in enumerate(raw_claims, start=1):
        evidence, problems = [], []
        for item in raw.get("evidence") or []:
            source = by_id.get(item.get("source_id"))
            quote = (item.get("quote") or "").strip()
            if source is None:
                problems.append(f"names source {item.get('source_id')!r}, which is not in this report")
                continue
            if not texts[source["id"]]:
                evidence.append({"source_id": source["id"], "quote": quote, "found": None})
                continue
            if len(quote) < MIN_QUOTE_CHARS:
                problems.append(f"the quote from source {source['id']} is too short to check")
                continue
            if normalize(quote) not in texts[source["id"]]:
                problems.append(f"the quote is not in source {source['id']} ({source.get('name')})")
                continue
            evidence.append({"source_id": source["id"], "quote": quote, "found": True})
        claim = {
            "id": f"c{number}",
            "text": (raw.get("text") or "").strip(),
            "kind": raw.get("kind") if raw.get("kind") in KINDS else "FACT",
            "topic": raw.get("topic") if raw.get("topic") in TOPICS else "general",
            "note": (raw.get("note") or "").strip(),
            "evidence": evidence,
            "review": None,
        }
        if not claim["text"]:
            continue
        if not evidence:
            rejected.append({**claim, "reason": "; ".join(problems) or "it names no source"})
            continue
        if problems:
            claim["note"] = (claim["note"] + " " if claim["note"] else "") + "Some quotes were dropped: " + "; ".join(problems) + "."
        usable = set()
        for item in evidence:
            source = by_id[item["source_id"]]
            if source.get("verification_status") == "QUESTIONABLE":
                continue
            if item["found"] is None and source.get("verification_status") != "RELIABLE":
                continue
            usable.add(publisher_key(source))
        claim["independent_sources"] = len(usable)
        claim["check"] = "SUPPORTED" if len(usable) >= 2 else ("SINGLE_SOURCE" if usable else "UNCERTAIN")
        best = {"SUPPORTED": "high", "SINGLE_SOURCE": "medium", "UNCERTAIN": "low"}[claim["check"]]
        given = raw.get("confidence")
        order = ["low", "medium", "high"]
        # The AI may lower its confidence, never raise it above what the sources allow.
        claim["confidence"] = given if given in order and order.index(given) < order.index(best) else best
        claims.append(claim)
    return claims, rejected


def answer_questions(questions: List[str], claims: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """For each question of the brief, the claims that speak to it; a question with none stays open."""
    answers = []
    for question in questions or []:
        wanted = keywords(question)
        related = [c["id"] for c in claims if c["check"] != "UNCERTAIN" and len(_words(c["text"]) & wanted) >= max(1, min(2, len(wanted)))]
        answers.append({"question": question, "claims": related[:8], "open": not related})
    return answers


def sections(claims: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Claim ids per part of the report. A fact without usable support is listed as uncertain."""
    out: Dict[str, List[str]] = {"facts": [], "interpretations": [], "legends": [], "disputed": [], "uncertain": []}
    for claim in claims:
        if claim.get("review") == "WRONG":
            continue
        if claim["kind"] == "FACT":
            # a person's "verified" is enough to state it as a fact, even with weak support in the sources
            usable = claim["check"] != "UNCERTAIN" or claim.get("review") == "VERIFIED"
            out["facts" if usable else "uncertain"].append(claim["id"])
        else:
            out[{"INTERPRETATION": "interpretations", "LEGEND": "legends", "DISPUTED": "disputed"}[claim["kind"]]].append(claim["id"])
    return out


def ai_source_view(sources: List[Dict[str, Any]], budget_chars: int = 48_000) -> List[Dict[str, Any]]:
    """What the AI is shown of each source: id, name, publisher and as much text as fits."""
    share = max(2_000, budget_chars // max(1, len(sources)))
    return [
        {"id": s["id"], "name": s.get("name"), "publisher": s.get("publisher"), "text": (s.get("text") or "")[:share]}
        for s in sources
    ]


def as_raw(output: ResearchClaimsOutput) -> List[Dict[str, Any]]:
    return [claim.model_dump() for claim in output.claims]


def first_problem(rejected: List[Dict[str, Any]]) -> Optional[str]:
    return rejected[0]["reason"] if rejected else None
