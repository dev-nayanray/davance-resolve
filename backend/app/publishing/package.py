"""Agent 10's publishing package, built from the project itself.

Titles, description, tags and hashtags come from the project's own content: your title, the plan, what is said in
the cut, the places and people you named, and the credits. Your changes (manual overrides) win and are kept for every
later run; a revision request adds words titles must have or avoid and keywords to add or leave out. An AI
provider may only suggest text, shown apart and marked; the free mock provider's text is placeholder text and is
never used.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from app.publishing.chapters import build_chapters, description_lines
from app.publishing.keywords import apply_keyword_changes, find_keywords

LIMITS = {"title": 100, "title_visible": 70, "description": 5000, "tags": 500, "hashtags": 3}
_DEFAULT_GOAL = re.compile(r"^Tell the story of .* clearly, using only checked facts\.?$")


def _main_cues(audio_plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    main = ((audio_plan or {}).get("subtitles") or {}).get("main") or {}
    return [c for c in main.get("cues") or [] if c.get("text")]


def _unique_lines(cues: List[Dict[str, Any]]) -> List[str]:
    seen, out = set(), []
    for cue in cues:
        text = cue["text"].strip()
        if text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


def _title_case(text: str) -> str:
    return " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in text.split())


def _has(text: str, word: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(word.strip())}(?!\w)", text, re.IGNORECASE) is not None


def gather(input_data: Dict[str, Any]) -> Dict[str, Any]:
    """Everything the package is made from, with where it came from."""
    brief = input_data.get("brief") or {}
    intake = input_data.get("project_intake") or {}
    plan = intake.get("production_plan") or {}
    direction = plan.get("direction") or {}
    goal = direction.get("goal") or brief.get("description") or ""
    if _DEFAULT_GOAL.match(goal.strip()):
        goal = ""  # the plan's stand-in goal is not the project's own words
    goal = goal or brief.get("topic") or ""
    script = [line.get("text", "") for s in ((plan.get("script") or {}).get("sections") or []) for line in s.get("lines") or []]
    cues = _main_cues(input_data.get("audio_plan") or {})
    research = input_data.get("research") or {}
    findings = [f.get("text", "") for key in ("facts", "interpretations") for f in research.get(key) or [] if isinstance(f, dict)]
    people = [p for p in brief.get("people") or [] if isinstance(p, dict) and p.get("name")]
    places = [p for p in brief.get("locations") or [] if isinstance(p, dict) and p.get("name")]
    credits = [c for c in (brief.get("credits") or []) if c] + [c for c in research.get("credits") or [] if c]
    return {
        "name": brief.get("name") or "", "title": brief.get("title") or "", "goal": goal, "type": brief.get("type") or "",
        "script": script, "spoken": _unique_lines(cues), "cues": cues, "research": findings,
        "people": people, "places": places, "credits": list(dict.fromkeys(credits)),
    }


def _titles(content: Dict[str, Any], keywords: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """(title, where it came from), best first."""
    names = {p["name"].lower() for p in content["places"]} | {p["name"].lower() for p in content["people"]}
    place = content["places"][0]["name"] if content["places"] else None
    # The topic: the strongest phrase that is not a name and repeats no word of the place ("Bay: Bay Morning").
    place_words = set(place.lower().split()) if place else set()
    candidates = [k["keyword"] for k in keywords if k["keyword"].lower() not in names]
    fresh = [k for k in candidates if not set(k.lower().split()) & place_words]
    topic = next((k for k in fresh if " " in k), None) or next(iter(fresh), None) or next(iter(candidates), None)
    person = content["people"][0] if content["people"] else None
    out: List[Tuple[str, str]] = []
    if content["title"]:
        out.append((content["title"], "your title (Finish page)"))
    if place and topic:
        out.append((f"{place}: {_title_case(topic)}", "the place you named and the project's strongest phrase"))
    first = content["spoken"][0].rstrip(".") if content["spoken"] else None
    if first and len(first) <= LIMITS["title_visible"]:
        out.append((first, "the first words spoken in the video"))
    if person and topic:
        role = (person.get("role") or "").strip()
        who = f"{role.lower()} {person['name']}" if role else person["name"]
        out.append((f"{_title_case(topic)} with {who}", "the strongest phrase and the person you named"))
    if content["name"]:
        out.append((content["name"], "the project name"))
    seen, unique = set(), []
    for title, source in out:
        title = title.strip()
        if title and title.lower() not in seen and len(title) <= LIMITS["title"]:
            seen.add(title.lower())
            unique.append((title, source))
    return unique


def _apply_title_rules(titles: List[Tuple[str, str]], require: List[str], avoid: List[str],
                       content: Dict[str, Any], notes: List[str]) -> List[Tuple[str, str]]:
    kept = [(t, s) for t, s in titles if not any(_has(t, w) for w in avoid)]
    if len(kept) < len(titles):
        notes.append(f"left out {len(titles) - len(kept)} title(s) with a word you asked to avoid ({', '.join(avoid)})")
    if require:
        having = [(t, s) for t, s in kept if all(_has(t, w) for w in require)]
        lacking = [(t, s) for t, s in kept if (t, s) not in having]
        # A title without a word you require gets it in front, when that still reads and fits.
        words = " ".join(_title_case(w) for w in require)
        for title, source in lacking:
            joined = f"{words}: {title}"
            if len(joined) <= LIMITS["title"] and not any(_has(joined, w) for w in avoid):
                having.append((joined, f"{source}, with the words you require"))
        if not having:
            notes.append(f"no title could include {', '.join(require)} within {LIMITS['title']} characters")
        kept = having
    return kept


def _hashtag(text: str) -> str:
    return "#" + "".join(w[:1].upper() + w[1:] for w in re.findall(r"\w+", text, re.UNICODE))


def _fit_tags(tags: List[str], notes: List[str]) -> List[str]:
    out, size = [], 0
    for tag in tags:
        cost = len(tag) + (2 if " " in tag else 0) + (1 if out else 0)  # YouTube counts quotes and commas
        if size + cost > LIMITS["tags"]:
            notes.append(f"tags stop at {LIMITS['tags']} characters; '{tag}' and later ones are left out")
            break
        out.append(tag)
        size += cost
    return out


def _description(content: Dict[str, Any], chapters: Dict[str, Any], hashtags: List[str]) -> str:
    parts: List[str] = []
    opening = content["goal"] or " ".join(content["spoken"][:2])
    if opening:
        parts.append(opening.strip())
    if chapters["youtube"]["ready"]:
        parts.append("Chapters:\n" + "\n".join(description_lines(chapters["chapters"])))
    people = [f"{p['name']}" + (f", {p['role']}" if p.get("role") else "") for p in content["people"]]
    places = [p["name"] + (f" ({p['lat']}, {p['lon']})" if p.get("lat") is not None and p.get("lon") is not None else "")
              for p in content["places"]]
    if people:
        parts.append("With: " + "; ".join(people))
    if places:
        parts.append("Filmed at: " + "; ".join(places))
    if hashtags:
        parts.append(" ".join(hashtags))
    return "\n\n".join(parts)


def with_sources(description: str, credits: List[str]) -> str:
    """Sources the approved research says must be credited go last, on every description, your own included."""
    credits = [c for c in credits if c]
    if not credits or "Sources:" in description:
        return description
    return (description.rstrip() + "\n\nSources:\n" + "\n".join(f"- {c}" for c in credits)).lstrip()


def _ai_suggestion(content: Dict[str, Any], keywords: List[Dict[str, Any]], chapters: Dict[str, Any],
                   change_request: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Ask the AI provider for wording. Kept apart from the package; the mock provider's text is marked and never used."""
    from app.agents.schemas import A10Output
    from app.ai.client import get_llm

    llm = get_llm()
    prompt = (
        f"Project: {content['name']}\nYour title: {content['title'] or '-'}\nGoal: {content['goal'] or '-'}\n"
        f"What is said: {' '.join(content['spoken'][:6])}\nKeywords: {', '.join(k['keyword'] for k in keywords)}\n"
        f"Chapters: {'; '.join(c['title'] for c in chapters['chapters'])}"
    )
    if change_request and change_request.get("comments"):
        prompt += f"\nThe owner asked for these changes: {change_request['comments']}"
    result = llm.structured(
        system_prompt=("You write YouTube titles and descriptions from the facts given. Do not invent facts, numbers or "
                       "search volumes. Titles under 70 characters."),
        user_prompt=prompt, output_model=A10Output,
        facts={"name": content["name"], "type": content["type"]},
    )
    if not result.ok or result.output is None:
        return {"provider": result.provider or getattr(llm, "name", ""), "error": (result.error or "no answer")[:200], "used": False}
    mock = (result.provider or getattr(llm, "name", "")) == "mock"
    return {
        "provider": result.provider or getattr(llm, "name", ""), "model": result.model, "mock": mock,
        "titles": list(result.output.titles)[:5], "description": result.output.description, "used": False,
        "note": ("mock provider: placeholder text, not a real AI suggestion; it is not used" if mock else
                 "a suggestion only: copy any of it into your own title or description if you want it"),
    }


def build_package(input_data: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    """The SEO package. `changes`: your overrides and revision words in force (see app.publishing.changes)."""
    content = gather(input_data)
    notes: List[str] = []
    warnings: List[str] = []
    render = input_data.get("render_metadata") or {}
    duration = render.get("duration_seconds")
    duration = float(duration["value"] if isinstance(duration, dict) else duration) if duration else None

    chapters = build_chapters(input_data.get("editing_plan") or {}, duration, content["places"], content["cues"],
                              changes.get("chapter_titles") or {})
    notes.extend(chapters["notes"])
    if not chapters["youtube"]["ready"]:
        notes.append("no chapters in the description: " + "; ".join(chapters["youtube"]["reasons"]))

    keywords = find_keywords({**content, "places": [p["name"] for p in content["places"]],
                              "people": [p["name"] for p in content["people"]]})
    keywords = apply_keyword_changes(keywords, changes.get("add_keywords") or [], changes.get("remove_keywords") or [])

    require, avoid = changes.get("require_words") or [], changes.get("avoid_words") or []
    titles = _apply_title_rules(_titles(content, keywords), require, avoid, content, notes)
    own_title = changes.get("title")
    if own_title:
        titles = [(own_title, "your title (Review page)")] + [(t, s) for t, s in titles if t.lower() != own_title.lower()]
        missing = [w for w in require if not _has(own_title, w)]
        if missing:
            notes.append(f"your title does not have {', '.join(missing)}; it is kept as you wrote it")
    if not titles:
        warnings.append("no title could be made from the project: give one on the Review page")
    for title, _ in titles:
        if len(title) > LIMITS["title_visible"]:
            notes.append(f"'{title[:40]}…' is {len(title)} characters; YouTube may cut it after about 70 in lists")

    hashtags = []
    people = {p["name"].lower() for p in content["people"]}
    phrases = [k["keyword"] for k in keywords if " " in k["keyword"] and k["keyword"].lower() not in people]
    for text in [p["name"] for p in content["places"]] + phrases:
        tag = _hashtag(text)
        if len(tag) > 1 and tag.lower() not in {h.lower() for h in hashtags} and not any(_has(text, w) for w in avoid):
            hashtags.append(tag)
        if len(hashtags) == LIMITS["hashtags"]:
            break

    tags = changes.get("tags") or [k["keyword"] for k in keywords if not any(_has(k["keyword"], w) for w in avoid)]
    tags = _fit_tags(tags, notes)

    description = with_sources(changes.get("description") or _description(content, chapters, hashtags), content["credits"])
    if titles and not changes.get("description") and not (content["goal"] or content["spoken"]):
        description = f"{titles[0][0]}.\n\n{description}".strip()
        notes.append("the project has no goal, topic or speech to describe it, so the description starts with the "
                     "title: write your own on the Review page")
    if len(description) > LIMITS["description"]:
        notes.append(f"the description is cut to {LIMITS['description']} characters")
        description = description[: LIMITS["description"]]
    if not description:
        warnings.append("the project has no text to describe it yet: give a description on the Review page")
    searches = [{"intent": "check by hand", "query": k["keyword"]} for k in keywords[:5]]

    try:
        ai = _ai_suggestion(content, keywords, chapters, input_data.get("owner_change_request"))
    except Exception as exc:  # noqa: BLE001 - a failed suggestion never stops the package
        ai = {"error": f"{type(exc).__name__}: {str(exc)[:160]}", "used": False}

    applied = sorted(k for k, v in changes.items() if v)
    return {
        "titles": [t for t, _ in titles],
        "title_sources": [{"title": t, "source": s} for t, s in titles],
        "chosen_title": titles[0][0] if titles else "",
        "description": description,
        "description_source": "your description (Review page)" if changes.get("description") else
                              "built from the plan, what is said, people, places and credits",
        "keywords": keywords,
        "tags": tags,
        "tags_source": "your tags (Review page)" if changes.get("tags") else "the keywords",
        "hashtags": hashtags,
        "chapters": chapters["chapters"],
        "chapter_check": chapters["youtube"],
        "limits": {
            "title": {"limit": LIMITS["title"], "longest": max((len(t) for t, _ in titles), default=0)},
            "description": {"limit": LIMITS["description"], "length": len(description)},
            "tags": {"limit": LIMITS["tags"], "length": sum(len(t) for t in tags) + max(len(tags) - 1, 0)},
        },
        "search_suggestions": searches,
        "ai_suggestion": ai,
        "changes_applied": applied,
        "notes": notes,
        "warnings": warnings,
    }
