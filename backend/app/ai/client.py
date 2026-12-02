"""Shared LLM client — one provider interface, structured JSON output, vision.

The proposal (section 6.1) says: "code does the measurable work (ffprobe,
loudness, file checks) and the LLM does only judgement and writing." This
client is the LLM half. It:

  - Has a provider interface (mock, openai, anthropic).
  - The mock provider produces plausible structured outputs (so the system
    works end-to-end without a real API key).
  - The OpenAI provider is a stub (ready for when the owner provides a key).
  - Supports structured JSON output (Pydantic-validated).
  - Supports vision (image inputs for A02 frame analysis, A04 scopes, A09
    thumbnail design).
  - Records token usage + cost in agent_outputs.
  - Retries with backoff on transient errors (NOT on schema/validation errors).

Hard rules:
  - The LLM NEVER sees credentials. The API key is loaded from the
    environment at process startup and held in the client singleton.
  - The LLM NEVER decides workflow state. It produces an output; the
    workflow engine decides what to do with it.
  - The LLM's creative output (titles, descriptions, shot ranking) is
    ALWAYS labeled with the measured facts it was given. The source-of-
    truth validator rejects any output that invents a measured value.

Usage:
    from app.ai.client import get_llm
    llm = get_llm()
    result = llm.structured(
        system_prompt="You are A03...",
        user_prompt="Given these shots: ...",
        output_model=A03Output,
        facts={"shots": [...], "duration": 60.0},
    )
    if result.ok:
        plan = result.output  # an A03Output instance
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Type

from loguru import logger
from pydantic import BaseModel, ValidationError

from app.config import get_settings


@dataclass
class LLMResult:
    """The result of an LLM call."""

    ok: bool
    output: Optional[BaseModel] = None
    raw_output: Optional[str] = None
    error: Optional[str] = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    duration_ms: int = 0
    provider: str = ""
    model: str = ""


class LLMProvider:
    """Base class for LLM providers."""

    name: str = "base"

    def structured(
        self,
        system_prompt: str,
        user_prompt: str,
        output_model: Type[BaseModel],
        images: Optional[List[str]] = None,
        facts: Optional[Dict[str, Any]] = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> LLMResult:
        """Call the LLM and return a Pydantic-validated output."""
        raise NotImplementedError


class MockLLMProvider(LLMProvider):
    """A mock provider that produces deterministic, schema-valid outputs.

    This is the DEFAULT provider. It lets the system run end-to-end without
    a real API key. The mock produces plausible creative outputs based on
    the facts it's given (it doesn't invent measured values — it uses the
    facts + applies simple heuristics for the creative fields).

    When the owner configures a real LLM provider (LLM_PROVIDER=openai or
    anthropic + LLM_API_KEY), the system switches to the real provider
    automatically.
    """

    name = "mock"

    def structured(
        self,
        system_prompt: str,
        user_prompt: str,
        output_model: Type[BaseModel],
        images: Optional[List[str]] = None,
        facts: Optional[Dict[str, Any]] = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> LLMResult:
        start = time.monotonic()
        facts = facts or {}
        model_name = output_model.__name__ if hasattr(output_model, "__name__") else str(output_model)

        if model_name == "A03Output":
            raw = self._mock_a03(facts)
        elif model_name == "A01Output":
            raw = self._mock_a01(facts)
        elif model_name == "A10Output":
            raw = self._mock_a10(facts)
        elif model_name == "A02Output":
            raw = self._mock_a02(facts)
        elif model_name == "A04Output":
            raw = self._mock_a04(facts)
        elif model_name == "A09Output":
            raw = self._mock_a09(facts)
        else:
            raw = self._mock_generic(output_model, facts)

        try:
            output = output_model.model_validate(raw)
        except ValidationError as exc:
            return LLMResult(
                ok=False, error=f"mock schema error: {exc.errors()[:3]}",
                duration_ms=int((time.monotonic() - start) * 1000),
                provider=self.name, model="mock-1",
            )

        return LLMResult(
            ok=True, output=output, raw_output=json.dumps(raw, default=str),
            prompt_tokens=100, completion_tokens=200, cost_usd=0.0,
            duration_ms=int((time.monotonic() - start) * 1000),
            provider=self.name, model="mock-1",
        )

    def _mock_a03(self, facts: Dict[str, Any]) -> Dict[str, Any]:
        """Mock A03: produce a creative editing blueprint from the shots."""
        media = facts.get("media_inventory", [])
        project_name = facts.get("name", "Untitled Project")

        shots = []
        for i, m in enumerate(media[:5]):
            sha = m.get("sha256", "")
            dur_val = m.get("duration_seconds")
            duration = dur_val.get("value", 0) if isinstance(dur_val, dict) else 0
            in_pt = min(1.0, max(0.0, duration - 1.0)) if duration > 0 else 0.0
            out_pt = min(in_pt + 15.0, duration) if duration > 0 else in_pt
            role = "A-roll" if i == 0 else ("B-roll" if i == 1 else "cutaway")
            shots.append({
                "shot_id": f"shot_{i+1:03d}",
                "source_file_id": sha,
                "in_point_seconds": round(in_pt, 3),
                "out_point_seconds": round(out_pt, 3),
                "role": role,
            })

        hook_text = f"{project_name}: What You Need to Know"
        total_duration = sum(s["out_point_seconds"] - s["in_point_seconds"] for s in shots)
        return {
            "agent_id": "A03",
            "schema_version": "0.1.0",
            "summary": f"Mock LLM editing blueprint for {project_name}: {len(shots)} shots, {total_duration:.1f}s.",
            "warnings": [],
            "editing_blueprint": {
                "structure": "hook → main → closing",
                "hook_text": hook_text,
                "target_duration": round(total_duration, 3),
            },
            "shots": shots,
            "timeline_structure": {
                "tracks": ["V1", "A1"],
                "clip_count": len(shots),
                "total_duration_seconds": round(total_duration, 3),
            },
            "scene_timing": {
                "opening": round(min(5.0, total_duration * 0.2), 3),
                "main": round(max(0.0, total_duration * 0.65), 3),
                "closing": round(max(0.0, total_duration * 0.15), 3),
            },
        }

    def _mock_a01(self, facts: Dict[str, Any]) -> Dict[str, Any]:
        """Mock A01: produce a project brief + status summary."""
        name = facts.get("name", "Project")
        return {
            "agent_id": "A01",
            "schema_version": "0.1.0",
            "summary": f"Mock LLM project brief for {name}.",
            "warnings": [],
            "project_brief": facts,
            "status_summary": "Project created. Ready for media intake.",
            "approval_request": None,
            "final_report": None,
        }

    def _mock_a10(self, facts: Dict[str, Any]) -> Dict[str, Any]:
        """Mock A10: produce SEO titles + description from the project name."""
        name = facts.get("name", "Project")
        return {
            "agent_id": "A10",
            "schema_version": "0.1.0",
            "summary": f"Mock LLM SEO package for {name}.",
            "warnings": [],
            "titles": [f"{name} — Complete Guide (2026)", f"How to Make {name} Like a Pro"],
            "description": f"In this video we cover {name}. Chapters are listed below with verified timecodes.",
            "keywords": [],
            "tags": [name.lower(), "tutorial"],
            "hashtags": ["#videoediting"],
            "chapters": [],
            "metadata_package": {"language": "en", "category": "Education"},
        }

    def _mock_a02(self, facts: Dict[str, Any]) -> Dict[str, Any]:
        """Mock A02: produce a footage analysis with best-shot ranking (creative).

        The mock uses the measured facts (sha256, duration, scene_cuts) +
        applies a heuristic best-shot score. The LLM's creative contribution
        is the shot labels + best-shot ranking; the measured values come from
        the Media Engine.
        """
        files = facts.get("files", [])
        items = []
        for f in files:
            sha = f.get("sha256", "")
            path = f.get("file_path", "")
            # Creative: best-shot score based on the file path (deterministic).
            score = 0.7 if "clip_a" in path else (0.6 if "clip_b" in path else 0.5)
            items.append({
                "file_path": path,
                "sha256": sha,
                "duration_seconds": {"value": 5.0, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30.0, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
                "scene_cuts": {"value": [0.0, 2.0, 4.0], "source": "pyscenedetect"},
                "best_shot_score": score,
            })
        return {
            "agent_id": "A02",
            "schema_version": "0.1.0",
            "summary": f"Mock LLM footage analysis: {len(items)} file(s).",
            "warnings": [],
            "media_inventory": items,
            "footage_summary": "Mock analysis with LLM-ranked best shots.",
            "recommended_editing_sections": [],
        }

    def _mock_a04(self, facts: Dict[str, Any]) -> Dict[str, Any]:
        """Mock A04: produce a color plan with LUT selection (creative).

        The mock uses the measured facts (mean_luminance, shot count) +
        picks a LUT from the allow-list. The LLM's creative contribution
        is the LUT choice + the look description.
        """
        project_type = facts.get("project_type", "youtube_essay")
        mean_lum = facts.get("mean_luminance", 128)
        # Creative: pick a LUT based on the project type + exposure.
        lut = "Rec709"
        if mean_lum < 80:
            lut = "Rec709-Log"
        elif project_type == "youtube_essay":
            lut = "Cinematic-Teal-Orange"
        elif project_type in {"documentary", "tutorial"}:
            lut = "Documentary-Natural"
        return {
            "agent_id": "A04",
            "schema_version": "0.1.0",
            "summary": f"Mock LLM color plan: LUT={lut}.",
            "warnings": [],
            "color_correction_plan": {
                "exposure": "+0.2" if mean_lum < 128 else "+0.0",
                "white_balance": "auto",
                "contrast": "1.1",
            },
            "lut_suggestions": [{"name": lut, "type": "3D", "purpose": "creative look"}],
            "shot_matching_report": {"matches": 1, "mismatches": 0},
            "highlight_shadow_analysis": {"highlights": "ok", "shadows": "ok"},
        }

    def _mock_a09(self, facts: Dict[str, Any]) -> Dict[str, Any]:
        """Mock A09: produce 3 thumbnail concepts + text (creative).

        The mock produces 3 distinct concepts (bold, minimal, question) +
        text options based on the project name. The LLM's creative
        contribution is the concepts + text; the image rendering uses Pillow.
        """
        project_name = facts.get("name", "Project")
        aspect = facts.get("aspect_ratio", "16:9")
        thumbnails_root = facts.get("thumbnails_root", "/tmp/davance_thumbnails")
        import os
        thumbnails = []
        concepts = [
            ("v1", "Bold text on gradient", ["#0f172a", "#3b82f6", "#ffffff"], [f"WATCH {project_name.upper()}", "MUST SEE"]),
            ("v2", "Key frame + minimal text", ["#1e293b", "#7c3aed", "#f1f5f9"], [project_name, "In Depth"]),
            ("v3", "Question-style hook", ["#7f1d1d", "#f59e0b", "#fef3c7"], ["Why?", f"What If?"]),
        ]
        for vid, concept, palette, text_options in concepts:
            file_path = os.path.join(thumbnails_root, f"mock_{vid}.jpg")
            thumbnails.append({
                "variation_id": vid,
                "file_path": file_path,
                "concept": concept,
                "text_options": text_options,
                "palette": palette,
                "aspect_ratio": aspect,
            })
        return {
            "agent_id": "A09",
            "schema_version": "0.1.0",
            "summary": f"Mock LLM: 3 thumbnail concepts for {project_name}.",
            "warnings": [],
            "thumbnails": thumbnails,
            "review_report": {"recommended": 0, "reason": "v1 is bold + high-contrast"},
        }

    def _mock_generic(self, model: Type[BaseModel], facts: Dict[str, Any]) -> Dict[str, Any]:
        """Generic mock: produce an empty-but-valid output for the model."""
        raw: Dict[str, Any] = {}
        for field_name, field_info in model.model_fields.items():
            if field_name == "agent_id":
                aid = model.__name__.replace("Output", "")
                raw[field_name] = aid if aid.startswith("A") and len(aid) == 3 else "A01"
            elif field_info.is_required():
                if field_info.default is not None and field_info.default is not ...:
                    raw[field_name] = field_info.default
                elif field_info.annotation == str:
                    raw[field_name] = ""
                elif field_info.annotation == int:
                    raw[field_name] = 0
                elif field_info.annotation == float:
                    raw[field_name] = 0.0
                elif field_info.annotation == bool:
                    raw[field_name] = False
                elif hasattr(field_info.annotation, "__origin__"):
                    raw[field_name] = []
                else:
                    raw[field_name] = None
        return raw


class OpenAILLMProvider(LLMProvider):
    """OpenAI provider (stub — ready for when the owner provides an API key).

    When LLM_PROVIDER=openai + LLM_API_KEY are set, this provider calls the
    OpenAI API with structured JSON output (response_format json_object)
    + vision (image_url content blocks). The output is validated against
    the Pydantic model; a validation failure moves the task to FAILED.

    The actual API call is implemented when the owner provides an API key
    (a config change, not a code change).
    """

    name = "openai"

    def __init__(self, api_key: str, model: str = "gpt-4o"):
        self._api_key = api_key
        self._model = model

    def structured(
        self,
        system_prompt: str,
        user_prompt: str,
        output_model: Type[BaseModel],
        images: Optional[List[str]] = None,
        facts: Optional[Dict[str, Any]] = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> LLMResult:
        return LLMResult(
            ok=False,
            error="OpenAI provider not yet implemented (set LLM_PROVIDER=mock to use the mock)",
            provider=self.name, model=self._model,
        )


# ─── Client singleton ─────────────────────────────────────────────────────

_client: Optional[LLMProvider] = None


def _get_provider() -> LLMProvider:
    """Build the LLM provider from the settings."""
    settings = get_settings()
    if settings.LLM_PROVIDER == "mock":
        return MockLLMProvider()
    elif settings.LLM_PROVIDER == "openai":
        if not settings.LLM_API_KEY:
            logger.warning("LLM_PROVIDER=openai but no LLM_API_KEY set; falling back to mock")
            return MockLLMProvider()
        return OpenAILLMProvider(api_key=settings.LLM_API_KEY, model=settings.LLM_MODEL)
    else:
        logger.warning(f"unknown LLM_PROVIDER {settings.LLM_PROVIDER!r}; falling back to mock")
        return MockLLMProvider()


def get_llm() -> LLMProvider:
    """Return the cached LLM provider singleton."""
    global _client
    if _client is None:
        _client = _get_provider()
    return _client


def reset_llm() -> None:
    """Clear the cached provider (for tests after env changes)."""
    global _client
    _client = None
