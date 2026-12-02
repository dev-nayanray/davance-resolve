"""OpenAI provider tests — with mocked httpx calls.

Tests:
  - The OpenAI provider calls the Chat Completions API with the right body.
  - The response is parsed as JSON + validated against the Pydantic model.
  - Vision support: image content blocks are included when images are passed.
  - Cost tracking: the cost is computed from the token usage.
  - Retry on 429 (exponential backoff).
  - Non-retryable 4xx (e.g. 401) returns immediately.
  - Schema validation failure returns ok=False with the schema errors.
  - JSON parse failure returns ok=False.
"""
from __future__ import annotations

import json
from unittest.mock import patch, MagicMock

import pytest

from app.ai.client import OpenAILLMProvider, LLMResult
from app.agents.schemas import A01Output, A03Output


def _mock_response(status_code: int, content: str = "", prompt_tokens: int = 100, completion_tokens: int = 200):
    """Build a mock httpx.Response."""
    mock = MagicMock()
    mock.status_code = status_code
    if status_code == 200 and content:
        mock.json.return_value = {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        }
    else:
        mock.text = content or "error"
    return mock


def test_openai_provider_calls_chat_completions():
    """The OpenAI provider calls POST /chat/completions with the right body."""
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o-mini")
    a01_json = json.dumps({
        "agent_id": "A01", "schema_version": "0.1.0",
        "summary": "test brief", "warnings": [],
        "project_brief": {}, "status_summary": "ok",
        "approval_request": None, "final_report": None,
    })
    with patch("httpx.post", return_value=_mock_response(200, a01_json)):
        result = provider.structured(
            system_prompt="You are A01.",
            user_prompt="Create a brief.",
            output_model=A01Output,
            facts={"name": "Test"},
        )
    assert result.ok
    assert isinstance(result.output, A01Output)
    assert result.output.summary == "test brief"
    assert result.provider == "openai"
    assert result.model == "gpt-4o-mini"


def test_openai_provider_tracks_cost():
    """The cost is computed from the token usage + the model's rate."""
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o-mini")
    a01_json = json.dumps({
        "agent_id": "A01", "schema_version": "0.1.0",
        "summary": "test", "warnings": [],
        "project_brief": {}, "status_summary": "ok",
        "approval_request": None, "final_report": None,
    })
    with patch("httpx.post", return_value=_mock_response(200, a01_json, prompt_tokens=1000, completion_tokens=500)):
        result = provider.structured(
            system_prompt="You are A01.",
            user_prompt="Create a brief.",
            output_model=A01Output,
        )
    assert result.ok
    # gpt-4o-mini: $0.15/1M prompt + $0.60/1M completion.
    # 1000 prompt * 0.15/1M + 500 completion * 0.60/1M = 0.00015 + 0.0003 = 0.00045
    assert 0.0003 < result.cost_usd < 0.0006


def test_openai_provider_includes_schema_in_system_prompt():
    """The system prompt includes the Pydantic model's JSON schema."""
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o-mini")
    a01_json = json.dumps({
        "agent_id": "A01", "schema_version": "0.1.0",
        "summary": "test", "warnings": [],
        "project_brief": {}, "status_summary": "ok",
        "approval_request": None, "final_report": None,
    })
    captured_body = {}
    def mock_post(url, json, headers, timeout):
        captured_body.update(json)
        return _mock_response(200, a01_json)
    with patch("httpx.post", side_effect=mock_post):
        provider.structured(
            system_prompt="You are A01.",
            user_prompt="Create a brief.",
            output_model=A01Output,
            facts={"name": "Test"},
        )
    # The system prompt includes the schema + the facts.
    system_content = captured_body["messages"][0]["content"]
    assert "JSON object" in system_content
    assert "agent_id" in system_content  # schema includes agent_id
    assert "Test" in system_content  # facts include the project name


def test_openai_provider_vision_includes_image_content_blocks():
    """Vision: when images are passed, the user content is a list with image_url blocks."""
    import tempfile, os
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o")
    a03_json = json.dumps({
        "agent_id": "A03", "schema_version": "0.1.0",
        "summary": "plan", "warnings": [],
        "editing_blueprint": {}, "shots": [],
        "timeline_structure": {}, "scene_timing": {},
    })
    captured_body = {}
    def mock_post(url, json, headers, timeout):
        captured_body.update(json)
        return _mock_response(200, a03_json)
    # Create a tiny test image.
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp.write(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")
        img_path = tmp.name
    try:
        with patch("httpx.post", side_effect=mock_post):
            provider.structured(
                system_prompt="You are A03.",
                user_prompt="Analyze this frame.",
                output_model=A03Output,
                images=[img_path],
            )
        # The user message content is a list (vision format).
        user_content = captured_body["messages"][1]["content"]
        assert isinstance(user_content, list)
        assert user_content[0]["type"] == "text"
        # The second block is the image_url.
        assert len(user_content) >= 2
        assert user_content[1]["type"] == "image_url"
        assert "base64" in user_content[1]["image_url"]["url"]
    finally:
        os.unlink(img_path)


def test_openai_provider_retry_on_429():
    """The provider retries on 429 (rate limit) with exponential backoff."""
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o-mini")
    a01_json = json.dumps({
        "agent_id": "A01", "schema_version": "0.1.0",
        "summary": "ok", "warnings": [],
        "project_brief": {}, "status_summary": "ok",
        "approval_request": None, "final_report": None,
    })
    # First 2 calls return 429; the 3rd succeeds.
    responses = [_mock_response(429, "rate limited"), _mock_response(429, "rate limited"), _mock_response(200, a01_json)]
    with patch("httpx.post", side_effect=responses):
        with patch("time.sleep"):  # don't actually sleep
            result = provider.structured(
                system_prompt="You are A01.",
                user_prompt="Create a brief.",
                output_model=A01Output,
            )
    assert result.ok
    assert result.output.summary == "ok"


def test_openai_provider_non_retryable_4xx():
    """A non-retryable 4xx (e.g. 401) returns immediately without retry."""
    provider = OpenAILLMProvider(api_key="sk-invalid", model="gpt-4o-mini")
    with patch("httpx.post", return_value=_mock_response(401, "invalid api key")):
        result = provider.structured(
            system_prompt="You are A01.",
            user_prompt="Create a brief.",
            output_model=A01Output,
        )
    assert not result.ok
    assert "401" in result.error


def test_openai_provider_schema_validation_failure():
    """A schema validation failure returns ok=False with the schema errors."""
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o-mini")
    # Invalid A01 output: missing required fields.
    invalid_json = json.dumps({"agent_id": "A01"})  # missing schema_version, summary, etc.
    with patch("httpx.post", return_value=_mock_response(200, invalid_json)):
        result = provider.structured(
            system_prompt="You are A01.",
            user_prompt="Create a brief.",
            output_model=A01Output,
        )
    assert not result.ok
    assert "schema error" in result.error


def test_openai_provider_json_parse_failure():
    """A non-JSON response returns ok=False."""
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o-mini")
    with patch("httpx.post", return_value=_mock_response(200, "not valid json")):
        result = provider.structured(
            system_prompt="You are A01.",
            user_prompt="Create a brief.",
            output_model=A01Output,
        )
    assert not result.ok
    assert "JSON parse error" in result.error


def test_openai_provider_timeout_retries():
    """A timeout is retried (3 attempts)."""
    import httpx
    provider = OpenAILLMProvider(api_key="sk-test", model="gpt-4o-mini")
    with patch("httpx.post", side_effect=httpx.TimeoutException("timeout")):
        with patch("time.sleep"):
            result = provider.structured(
                system_prompt="You are A01.",
                user_prompt="Create a brief.",
                output_model=A01Output,
            )
    assert not result.ok
    assert "timeout" in result.error
