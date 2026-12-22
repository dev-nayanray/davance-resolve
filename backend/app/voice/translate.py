"""Subtitle translation through the project's AI adapter.

Each cue's text is translated on its own, so the times stay those of the original. The
result is used only when the provider returns one line for every cue. With the mock
provider (the default, no cost) the "translation" is the original text marked with the
language code: it shows the flow works, not a translation, and the report says so.
"""
from __future__ import annotations

from typing import Any, Dict, List

from pydantic import BaseModel

LANGUAGE_NAMES = {
    "ja": "Japanese", "en": "English", "bn": "Bengali", "es": "Spanish", "fr": "French", "de": "German",
    "zh": "Chinese", "ko": "Korean", "hi": "Hindi", "ar": "Arabic", "pt": "Portuguese", "it": "Italian",
}


class TranslationOutput(BaseModel):
    language: str
    lines: List[str]


def translate_lines(lines: List[str], language: str) -> Dict[str, Any]:
    from app.ai.client import get_llm

    llm = get_llm()
    name = LANGUAGE_NAMES.get(language, language)
    result = llm.structured(
        system_prompt=(
            "You translate video subtitles. Return exactly one translated line for each input line, in the same "
            "order, keeping each line about as short as the original. Do not merge or split lines."
        ),
        user_prompt=f"Translate into {name} ({language}):\n" + "\n".join(f"{i + 1}. {t}" for i, t in enumerate(lines)),
        output_model=TranslationOutput,
        facts={"language": language, "lines": lines},
    )
    provider = getattr(result, "provider", None) or getattr(llm, "name", "unknown")
    if not result.ok or result.output is None:
        return {"ok": False, "provider": provider, "error": result.error or "no output"}
    out = list(result.output.lines)
    if len(out) != len(lines):
        return {"ok": False, "provider": provider, "error": f"got {len(out)} lines for {len(lines)} cues"}
    return {"ok": True, "provider": provider, "model": getattr(result, "model", None), "lines": out,
            "mock": provider == "mock"}
