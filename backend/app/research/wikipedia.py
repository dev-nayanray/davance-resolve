"""Fetch one Wikipedia article as a research source (free, no key; off unless RESEARCH_WIKIPEDIA_ENABLED).

The article's plain text is stored so that quotes can be checked against it, together with its licence
(CC BY-SA 4.0), a credit line, and a link to the exact revision that was read.
"""
from __future__ import annotations

from typing import Any, Dict
from urllib.parse import quote

import httpx

from app.config import get_settings

USER_AGENT = "DavanceResolveResearch/0.1 (research source fetch)"
MAX_TEXT_CHARS = 60_000


class WikipediaError(RuntimeError):
    pass


def fetch_article(title: str, *, client: httpx.Client | None = None) -> Dict[str, Any]:
    """Return the fields of a research source for the article, or raise WikipediaError."""
    settings = get_settings()
    if not settings.RESEARCH_WIKIPEDIA_ENABLED:
        raise WikipediaError("fetching from Wikipedia is switched off (RESEARCH_WIKIPEDIA_ENABLED=false)")
    title = (title or "").strip()
    if not title:
        raise WikipediaError("give the title of the article")
    language = (settings.RESEARCH_WIKIPEDIA_LANGUAGE or "en").strip().lower()
    if not language.isalpha() or len(language) > 12:
        raise WikipediaError(f"RESEARCH_WIKIPEDIA_LANGUAGE {language!r} is not a Wikipedia language code")
    params = {
        "action": "query", "format": "json", "formatversion": "2", "redirects": "1",
        "prop": "extracts|info", "explaintext": "1", "inprop": "url", "titles": title,
    }
    own_client = client is None
    client = client or httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT})
    try:
        response = client.get(f"https://{language}.wikipedia.org/w/api.php", params=params)
    except httpx.HTTPError as exc:
        raise WikipediaError(f"Wikipedia did not answer: {exc!r}") from exc
    finally:
        if own_client:
            client.close()
    if response.status_code != 200:
        raise WikipediaError(f"Wikipedia answered {response.status_code}")
    pages = (response.json().get("query") or {}).get("pages") or []
    page = pages[0] if pages else {}
    if not page or page.get("missing") or page.get("invalid"):
        raise WikipediaError(f"no Wikipedia article is called {title!r}")
    text = (page.get("extract") or "").strip()
    if not text:
        raise WikipediaError(f"the article {page.get('title')!r} has no text")
    real_title = page.get("title") or title
    url = page.get("fullurl") or f"https://{language}.wikipedia.org/wiki/{quote(real_title.replace(' ', '_'))}"
    revision = page.get("lastrevid")
    reference = f"https://{language}.wikipedia.org/w/index.php?title={quote(real_title.replace(' ', '_'))}&oldid={revision}" if revision else url
    return {
        "name": f"Wikipedia: {real_title}",
        "reference": reference,
        "publisher": f"Wikipedia contributors ({language}.wikipedia.org)",
        "kind": "web",
        "origin": "wikipedia",
        "license_type": "CC-BY-SA-4.0",
        "usage_restrictions": "Text is CC BY-SA 4.0. Pictures on the page have their own licences; check each one before use.",
        "attribution": f'"{real_title}", Wikipedia contributors, CC BY-SA 4.0, {reference}',
        "notes": "Encyclopedia written by volunteers: good for orientation; confirm key facts in a second, independent source.",
        "text": text[:MAX_TEXT_CHARS],
    }
