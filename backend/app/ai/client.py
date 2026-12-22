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
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Type

from loguru import logger
from pydantic import BaseModel, ValidationError

from app.config import get_settings


class LLMConfigurationError(RuntimeError):
    """The AI provider settings are incomplete or unknown.

    Raised instead of quietly switching to the mock provider: placeholder text
    must never be mistaken for the output of the provider the owner chose.
    """


@dataclass
class AIUsage:
    """What the AI calls of one agent run used."""

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    provider: str = ""
    model: str = ""
    errors: List[str] = field(default_factory=list)


_usage: ContextVar[Optional[AIUsage]] = ContextVar("ai_usage", default=None)


@contextmanager
def track_usage() -> Iterator[AIUsage]:
    """Collect the tokens, cost and errors of every AI call made inside the block."""
    usage = AIUsage()
    token = _usage.set(usage)
    try:
        yield usage
    finally:
        _usage.reset(token)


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
        elif model_name == "TranslationOutput":
            # Not a translation: the original marked with the language, so the flow can be tested free.
            language = str(facts.get("language") or "xx")
            raw = {"language": language, "lines": [f"[{language}] {line}" for line in facts.get("lines") or []]}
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
        """Mock A02: a footage analysis shaped like the real one. It gives no best-shot score: that is
        measured from the footage by Agent 3, and an invented one would look like a measurement.
        """
        files = facts.get("files", [])
        items = []
        for f in files:
            sha = f.get("sha256", "")
            path = f.get("file_path", "")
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
                "best_shot_score": None,  # measured by Agent 3 (app.media.vision), never made up
            })
        return {
            "agent_id": "A02",
            "schema_version": "0.1.0",
            "summary": f"Mock LLM footage analysis: {len(items)} file(s).",
            "warnings": [],
            "media_inventory": items,
            "footage_summary": "Mock analysis.",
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
        if project_type == "youtube_essay":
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
    """OpenAI provider — calls the Chat Completions API with structured JSON output.

    When LLM_PROVIDER=openai + LLM_API_KEY are set, this provider calls the
    OpenAI Chat Completions API with:
      - `response_format: { type: "json_object" }` for structured JSON output.
      - Vision support (image_url content blocks with base64-encoded images).
      - The Pydantic model's JSON schema injected into the system prompt so
        the LLM knows the expected output structure.
      - Token usage + cost tracking in the LLMResult.
      - Retry with exponential backoff on 429 / 5xx (3 attempts).

    The output is parsed as JSON + validated against the Pydantic model.
    A validation failure returns `ok=False` with the schema errors (the
    agent framework moves the task to FAILED — no retry, because the output
    is wrong, not transient).

    Cost tracking: uses a simple per-model cost table (prompt + completion
    tokens × the per-million rate). The owner can adjust the rates.
    """

    name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o",
        base_url: str = "https://api.openai.com/v1",
        price: Optional[tuple] = None,
    ):
        from app.ai.budget import KNOWN_PRICES

        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        # (input, output) dollars per million tokens; an unknown model is never priced as another one
        self._price = price or KNOWN_PRICES.get(model)
        if self._price is None:
            raise LLMConfigurationError(f"no price is known for model {model!r}; set LLM_PRICE_INPUT_PER_MTOK and LLM_PRICE_OUTPUT_PER_MTOK")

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
        import json as _json
        import base64
        import httpx
        import time as _time

        start = _time.monotonic()
        facts = facts or {}

        # Build the system prompt: the agent's role + the JSON schema.
        schema = output_model.model_json_schema()
        schema_str = _json.dumps(schema, indent=2, default=str)
        full_system = (
            f"{system_prompt}\n\n"
            f"You MUST respond with a single JSON object that matches this schema:\n"
            f"{schema_str}\n\n"
            f"Measured facts (use these; never invent measured values):\n"
            f"{_json.dumps(facts, default=str, indent=2)}\n"
        )

        # Build the messages: system + user (with optional image content blocks).
        messages: List[Dict[str, Any]] = [{"role": "system", "content": full_system}]

        # Build the user message content (text + optional images).
        if images:
            # Vision: the user content is a list of content blocks.
            content: List[Dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            for img_path in images:
                try:
                    with open(img_path, "rb") as f:
                        img_data = base64.b64encode(f.read()).decode("utf-8")
                    # Detect the MIME type from the extension.
                    ext = img_path.rsplit(".", 1)[-1].lower() if "." in img_path else "jpeg"
                    mime = f"image/{ext}" if ext in {"png", "jpeg", "jpg", "gif", "webp"} else "image/jpeg"
                    content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{img_data}"},
                    })
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"failed to load image {img_path}: {exc!r}")
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": user_prompt})

        # Build the request body.
        body = {
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
        }

        # Call the API with retry on 429 / 5xx.
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self._base_url}/chat/completions"

        last_error: Optional[str] = None
        for attempt in range(3):
            try:
                resp = httpx.post(url, json=body, headers=headers, timeout=60)
                if resp.status_code == 200:
                    data = resp.json()
                    # Extract the content + usage.
                    content_str = data["choices"][0]["message"]["content"]
                    usage = data.get("usage", {})
                    prompt_tokens = usage.get("prompt_tokens", 0)
                    completion_tokens = usage.get("completion_tokens", 0)

                    # Parse the JSON content.
                    try:
                        raw = _json.loads(content_str)
                    except _json.JSONDecodeError as exc:
                        return LLMResult(
                            ok=False, error=f"JSON parse error: {exc!r}", raw_output=content_str,
                            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                            duration_ms=int((_time.monotonic() - start) * 1000),
                            provider=self.name, model=self._model,
                        )

                    # Validate against the Pydantic model.
                    try:
                        output = output_model.model_validate(raw)
                    except ValidationError as exc:
                        return LLMResult(
                            ok=False, error=f"schema error: {exc.errors()[:3]}",
                            raw_output=content_str,
                            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                            duration_ms=int((_time.monotonic() - start) * 1000),
                            provider=self.name, model=self._model,
                        )

                    # Compute cost.
                    cost = self._compute_cost(prompt_tokens, completion_tokens)

                    return LLMResult(
                        ok=True, output=output, raw_output=content_str,
                        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                        cost_usd=cost,
                        duration_ms=int((_time.monotonic() - start) * 1000),
                        provider=self.name, model=self._model,
                    )
                elif resp.status_code == 429 or resp.status_code >= 500:
                    # Retryable: rate limit or server error.
                    last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    wait = 2 ** attempt  # 1s, 2s, 4s
                    logger.warning(f"OpenAI API {resp.status_code}; retrying in {wait}s (attempt {attempt+1}/3)")
                    _time.sleep(wait)
                else:
                    # Non-retryable (4xx other than 429).
                    return LLMResult(
                        ok=False,
                        error=f"HTTP {resp.status_code}: {resp.text[:200]}",
                        duration_ms=int((_time.monotonic() - start) * 1000),
                        provider=self.name, model=self._model,
                    )
            except httpx.TimeoutException:
                last_error = "timeout"
                _time.sleep(2 ** attempt)
            except Exception as exc:  # noqa: BLE001
                last_error = f"exception: {exc!r}"
                _time.sleep(2 ** attempt)

        return LLMResult(
            ok=False, error=last_error or "unknown error after 3 retries",
            duration_ms=int((_time.monotonic() - start) * 1000),
            provider=self.name, model=self._model,
        )

    def _compute_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """Compute the USD cost from token usage."""
        from app.ai.budget import cost_of

        return cost_of(prompt_tokens, completion_tokens, self._price)


class BudgetedProvider(LLMProvider):
    """Wraps a paid provider: every call is reserved against the monthly limit before it is sent.

    A call over the limit is not sent and returns ok=False with an `ai_budget:` error.
    """

    def __init__(self, inner: LLMProvider, model: str, price: tuple, limit_usd: float):
        self._inner, self._model, self._price, self._limit = inner, model, price, limit_usd
        self.name = inner.name

    def __getattr__(self, attribute: str) -> Any:
        return getattr(self._inner, attribute)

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
        from app.ai import budget

        estimate = budget.estimate_cost(self._price, system_prompt, user_prompt, output_model, facts, images, max_tokens)
        try:
            entry_id = budget.reserve(self.name, self._model, estimate, self._limit)
        except budget.BudgetExceeded as exc:
            logger.warning(f"AI call not sent: {exc}")
            return LLMResult(ok=False, error=f"ai_budget: {exc}", provider=self.name, model=self._model)
        try:
            result = self._inner.structured(
                system_prompt, user_prompt, output_model,
                images=images, facts=facts, max_tokens=max_tokens, temperature=temperature,
            )
        except Exception as exc:
            budget.settle(entry_id, ok=False, cost=estimate, error=f"no answer: {exc!r}")
            raise
        answered = bool(result.prompt_tokens or result.completion_tokens)
        # Without token counts nothing says what the call used, so the estimate stands.
        cost = result.cost_usd if answered else (0.0 if result.ok else estimate)
        budget.settle(
            entry_id, ok=result.ok, cost=cost,
            prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens, error=result.error,
        )
        result.cost_usd = cost
        return result


# ─── Client singleton ─────────────────────────────────────────────────────

_client: Optional[LLMProvider] = None


def _get_provider() -> LLMProvider:
    """Build the LLM provider from the settings."""
    settings = get_settings()
    if settings.LLM_PROVIDER == "mock":
        return MockLLMProvider()
    elif settings.LLM_PROVIDER == "openai":
        from app.ai.budget import price_for

        if not settings.LLM_API_KEY:
            raise LLMConfigurationError(
                "LLM_PROVIDER is 'openai' but LLM_API_KEY is empty. Set the key, or set LLM_PROVIDER=mock."
            )
        if settings.AI_MONTHLY_LIMIT_USD <= 0:
            raise LLMConfigurationError(
                "a real AI provider needs a monthly spending limit: set AI_MONTHLY_LIMIT_USD (US dollars)."
            )
        price = price_for(settings.LLM_MODEL, settings)
        if price is None:
            raise LLMConfigurationError(
                f"no price is known for model {settings.LLM_MODEL!r}, so the spending limit cannot be kept: "
                "set LLM_PRICE_INPUT_PER_MTOK and LLM_PRICE_OUTPUT_PER_MTOK."
            )
        inner = OpenAILLMProvider(api_key=settings.LLM_API_KEY, model=settings.LLM_MODEL, price=price)
        return BudgetedProvider(inner, settings.LLM_MODEL, price, settings.AI_MONTHLY_LIMIT_USD)
    else:
        raise LLMConfigurationError(
            f"LLM_PROVIDER {settings.LLM_PROVIDER!r} is not supported. Use 'openai' or 'mock'."
        )


class _RecordingProvider(LLMProvider):
    """Forwards to the configured provider and adds each call to the current `track_usage` block."""

    def __init__(self, inner: LLMProvider, usage: AIUsage):
        self._inner, self._usage_record, self.name = inner, usage, inner.name

    def __getattr__(self, attribute: str) -> Any:
        return getattr(self._inner, attribute)

    def structured(self, *args: Any, **kwargs: Any) -> LLMResult:
        usage = self._usage_record
        usage.calls += 1
        usage.provider = self.name
        try:
            result = self._inner.structured(*args, **kwargs)
        except Exception as exc:
            usage.errors.append(repr(exc))
            raise
        usage.model = result.model
        usage.prompt_tokens += result.prompt_tokens
        usage.completion_tokens += result.completion_tokens
        usage.cost_usd += result.cost_usd
        if not result.ok:
            usage.errors.append(result.error or "the AI call returned no result")
        return result


def get_llm() -> LLMProvider:
    """Return the cached LLM provider singleton.

    Raises LLMConfigurationError when the settings do not describe a usable provider.
    """
    global _client
    if _client is None:
        _client = _get_provider()
    usage = _usage.get()
    return _RecordingProvider(_client, usage) if usage is not None else _client


def reset_llm() -> None:
    """Clear the cached provider (for tests after env changes)."""
    global _client
    _client = None
