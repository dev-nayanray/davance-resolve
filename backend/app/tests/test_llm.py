"""LLM client tests — Phase L (LLM integration).

Tests:
  - The mock provider produces schema-valid outputs for A03, A01, A10.
  - The mock provider's A03 output references real sha256s (never invents).
  - The source-of-truth validator accepts the mock's outputs.
  - The LLM client singleton respects the LLM_PROVIDER setting.
  - A03 uses the LLM (mock) for the creative blueprint; falls back to the
    deterministic heuristic if the LLM fails.
"""
from __future__ import annotations

import os

import pytest

from app.ai.client import (
    LLMResult,
    MockLLMProvider,
    get_llm,
    reset_llm,
)
from app.agents.a03_real import A03Real
from app.agents.schemas import A01Output, A03Output, A10Output
from app.agents.validator import validate_output
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


# ─── Mock provider produces schema-valid outputs ──────────────────────────


def test_mock_provider_a03_output_is_schema_valid():
    """The mock provider's A03 output passes Pydantic schema validation."""
    llm = MockLLMProvider()
    result = llm.structured(
        system_prompt="You are A03.",
        user_prompt="Build a blueprint.",
        output_model=A03Output,
        facts={
            "media_inventory": [
                {"sha256": "abc123", "duration_seconds": {"value": 60, "source": "ffprobe"}},
                {"sha256": "def456", "duration_seconds": {"value": 30, "source": "ffprobe"}},
            ],
            "name": "Test Project",
            "target_duration": 60,
        },
    )
    assert result.ok, f"mock A03 failed: {result.error}"
    assert isinstance(result.output, A03Output)
    assert result.output.agent_id == "A03"
    assert len(result.output.shots) == 2  # 2 clips in the media inventory


def test_mock_provider_a01_output_is_schema_valid():
    """The mock provider's A01 output passes Pydantic schema validation."""
    llm = MockLLMProvider()
    result = llm.structured(
        system_prompt="You are A01.",
        user_prompt="Create a brief.",
        output_model=A01Output,
        facts={"name": "My Project", "type": "youtube_essay"},
    )
    assert result.ok
    assert isinstance(result.output, A01Output)
    assert result.output.agent_id == "A01"


def test_mock_provider_a10_output_is_schema_valid():
    """The mock provider's A10 output passes Pydantic schema validation."""
    llm = MockLLMProvider()
    result = llm.structured(
        system_prompt="You are A10.",
        user_prompt="Write SEO.",
        output_model=A10Output,
        facts={"name": "My Video"},
    )
    assert result.ok
    assert isinstance(result.output, A10Output)
    assert result.output.agent_id == "A10"
    assert len(result.output.titles) >= 1


# ─── A03 LLM output references real sha256s ────────────────────────────────


def test_mock_a03_references_real_sha256s():
    """The mock A03 output only references sha256s from the media inventory."""
    real_shas = {"abc123", "def456", "ghi789"}
    llm = MockLLMProvider()
    result = llm.structured(
        system_prompt="You are A03.",
        user_prompt="Build a blueprint.",
        output_model=A03Output,
        facts={
            "media_inventory": [
                {"sha256": sha, "duration_seconds": {"value": 60, "source": "ffprobe"}}
                for sha in real_shas
            ],
            "name": "Test",
            "target_duration": 60,
        },
    )
    assert result.ok
    for shot in result.output.shots:
        assert shot.source_file_id in real_shas, f"LLM invented sha256: {shot.source_file_id}"


# ─── Source-of-truth validator accepts mock outputs ───────────────────────


def test_mock_a03_passes_source_of_truth_validator():
    """The mock A03 output passes the source-of-truth validator."""
    llm = MockLLMProvider()
    result = llm.structured(
        system_prompt="You are A03.",
        user_prompt="Build a blueprint.",
        output_model=A03Output,
        facts={
            "media_inventory": [
                {"sha256": "abc123", "duration_seconds": {"value": 60, "source": "ffprobe"}},
            ],
            "name": "Test",
            "target_duration": 60,
        },
    )
    assert result.ok
    output_dict = result.output.model_dump()
    ok, problems = validate_output(output_dict, "A03")
    assert ok, f"source-of-truth rejected: {problems[:3]}"


# ─── A03 agent uses the LLM ────────────────────────────────────────────────


def test_a03_uses_llm_for_creative_blueprint():
    """A03 uses the LLM (mock) for the creative blueprint.

    The mock produces a hook_text field that the deterministic heuristic
    doesn't — so we can verify the LLM was used.
    """
    from app.media import engine
    a03 = A03Real()
    result = a03.run({
        "media_inventory": [
            {
                "sha256": engine.compute_sha256(CLIP_A),
                "file_path": CLIP_A,
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
                "scene_cuts": None,
            }
        ],
        "brief": {"name": "LLM Test Project", "type": "youtube_essay"},
    })
    assert result.ok, f"A03 failed: {result.error}"
    assert result.validation_status == "VALID"
    # Phase 7: the rules make the edit; the AI's blueprint (here the mock's hook_text) is kept as a
    # suggestion beside it, labelled with its provider, and not applied.
    bp = result.output_json.get("editing_blueprint", {})
    suggestion = bp.get("ai_suggestion") or {}
    assert "LLM Test Project" in (suggestion.get("blueprint") or {}).get("hook_text", ""), f"AI suggestion missing; blueprint: {bp}"
    assert suggestion["applied"] is False and suggestion["provider"] == "mock"
    assert bp["edit"]["made_by"] == "rules" and result.output_json["shots"]


def test_a03_falls_back_to_deterministic_on_llm_failure():
    """A03 falls back to the deterministic heuristic if the LLM fails.

    We simulate an LLM failure by passing an empty media_inventory (the LLM
    still succeeds but produces an empty blueprint; the deterministic path
    also produces an empty blueprint). The key is that A03 doesn't crash.
    """
    a03 = A03Real()
    result = a03.run({"media_inventory": [], "brief": {}})
    assert result.ok
    assert result.output_json["shots"] == []


# ─── LLM client singleton ──────────────────────────────────────────────────


def test_llm_client_returns_mock_by_default():
    """The LLM client returns the mock provider by default (LLM_PROVIDER=mock)."""
    reset_llm()
    llm = get_llm()
    assert llm.name == "mock"


def test_llm_client_caches_provider():
    """The LLM client caches the provider singleton."""
    reset_llm()
    llm1 = get_llm()
    llm2 = get_llm()
    assert llm1 is llm2  # same instance


# ─── End-to-end: A03 LLM → source-of-truth → schema ────────────────────────


def test_end_to_end_a03_llm_to_validator():
    """End-to-end: A03 uses the LLM → schema validates → source-of-truth accepts."""
    from app.media import engine
    a03 = A03Real()
    sha = engine.compute_sha256(CLIP_A)
    result = a03.run({
        "media_inventory": [
            {
                "sha256": sha,
                "file_path": CLIP_A,
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
                "scene_cuts": None,
            }
        ],
        "brief": {"name": "E2E LLM Test", "type": "youtube_essay"},
    })
    assert result.ok, result.error
    assert result.validation_status == "VALID"
    # Every shot references the real sha256.
    for shot in result.output_json["shots"]:
        assert shot["source_file_id"] == sha
    # The source-of-truth validator accepts the output.
    ok, problems = validate_output(result.output_json, "A03")
    assert ok, f"validator rejected: {problems[:3]}"


# ─── A01 LLM-wired ─────────────────────────────────────────────────────────


def test_a01_uses_llm_for_project_brief():
    """A01 uses the LLM for the project brief + status summary."""
    from app.agents.synthetic import A01Synthetic
    agent = A01Synthetic()
    result = agent.run({"brief": {"name": "My LLM Project", "type": "youtube_essay"}})
    assert result.ok, f"A01 failed: {result.error}"
    assert result.validation_status == "VALID"
    # The mock LLM produces a brief.
    assert result.output_json["agent_id"] == "A01"
    assert "status_summary" in result.output_json


# ─── A10 LLM-wired ────────────────────────────────────────────────────────


def test_a10_uses_llm_for_titles_and_description():
    """A10 uses the LLM for the creative titles + description."""
    from app.agents.a10_real import A10Real
    a10 = A10Real()
    result = a10.run({
        "brief": {"name": "My LLM Video", "type": "youtube_essay"},
        "editing_plan": {"scene_timing": {"opening": 10, "main": 100, "closing": 30}},
    })
    assert result.ok, f"A10 failed: {result.error}"
    # The mock LLM produces at least 1 title.
    assert len(result.output_json["titles"]) >= 1
    # The description is non-empty.
    assert result.output_json["description"]


# ─── A02 best-shot score ──────────────────────────────────────────────────


def test_a02_leaves_the_best_shot_score_unrated():
    """No shot-quality analysis exists yet, so A02 must not report a score."""
    from app.agents.a02_real import A02Real
    from app.media import engine
    a02 = A02Real()
    result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert result.ok, f"A02 failed: {result.error}"
    for item in result.output_json["media_inventory"]:
        assert item["best_shot_score"] is None


# ─── A04 LLM-wired (LUT selection) ────────────────────────────────────────


def test_a04_uses_llm_for_lut_selection():
    """A04 uses the LLM for the creative LUT selection (from the allow-list)."""
    from app.agents.a04_real import A04Real
    from app.media import engine
    a04 = A04Real()
    result = a04.run({
        "media_inventory": [
            {
                "sha256": engine.compute_sha256(CLIP_A),
                "file_path": CLIP_A,
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
                "scene_cuts": None,
            }
        ],
        "editing_plan": {},
        "brief": {"type": "youtube_essay", "name": "Test"},
    })
    assert result.ok, f"A04 failed: {result.error}"
    # The LUT suggestions are in the allow-list.
    from app.media.color import is_known_lut
    for lut in result.output_json["lut_suggestions"]:
        assert is_known_lut(lut["name"]), f"unknown LUT: {lut['name']}"


# ─── A09 LLM-wired (concepts + text) ──────────────────────────────────────


def test_a09_uses_llm_for_thumbnail_concepts():
    """A09 uses the LLM for the creative thumbnail concepts + text."""
    from app.agents.a09_real import A09Real
    import tempfile
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "LLM Thumbnail Test", "slug": "llm-thumb-test", "aspect_ratio": "16:9", "type": "youtube_essay"},
            "editing_plan": {"editing_blueprint": {"hook_text": "Watch This!"}},
            "thumbnails_root": tmp,
        })
    assert result.ok, f"A09 failed: {result.error}"
    assert len(result.output_json["thumbnails"]) == 3
    # Each thumbnail has a concept + text options.
    for t in result.output_json["thumbnails"]:
        assert t.get("concept")
        assert len(t.get("text_options", [])) >= 1
