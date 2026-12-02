"""Agent framework + source-of-truth validator tests."""
from __future__ import annotations

from app.agents.synthetic import get_agent
from app.agents.validator import validate_output


def test_a02_synthetic_passes_validation():
    """The A02 synthetic agent produces output that passes the source-of-truth validator."""
    agent = get_agent("A02")
    result = agent.run({"files": [{"file_path": "test.mp4", "sha256": "abc"}]})
    assert result.ok, f"validation failed: {result.error}"
    assert result.validation_status == "VALID"
    assert result.output_json["agent_id"] == "A02"


def test_a07_qc_produces_sourced_checks():
    """The A07 QC agent produces a QC report where every check has a
    deterministic tool source.

    Phase 4: A07 is now real (pre-render QC with FFprobe). When called with
    no media, it produces a PASS_WITH_WARNINGS or FAIL report (the QC checks
    are still sourced; only the pass/fail depends on the input).
    """
    agent = get_agent("A07")
    result = agent.run({})
    assert result.ok, result.error
    # Every check has a deterministic tool source.
    for check in result.output_json["qc_report"]:
        assert check["tool"] in {"ffprobe", "ffmpeg", "pyloudnorm", "sha256", "existence"}


def test_a09_produces_exactly_three_thumbnails():
    """A09 produces exactly 3 thumbnail variations (schema-enforced)."""
    agent = get_agent("A09")
    result = agent.run({})
    assert result.ok, result.error
    assert len(result.output_json["thumbnails"]) == 3


def test_a10_keywords_have_sources():
    """A10 keyword search volumes carry a `source` provenance."""
    agent = get_agent("A10")
    result = agent.run({})
    assert result.ok, result.error
    for kw in result.output_json["keywords"]:
        sv = kw["search_volume"]
        assert sv is not None
        assert sv["source"] in {"web_lookup", "ffprobe", "ffmpeg", "pyscenedetect", "phash", "pyloudnorm", "whisper", "human_input", "unknown"}


def test_validator_rejects_unknown_source_on_measured_field():
    """A SourcedValue with source='unknown' on a HARD_MEASURED_FIELD is rejected."""
    bad_output = {
        "agent_id": "A02",
        "duration_seconds": {"value": 60, "source": "unknown"},  # invalid: duration must be from a tool
    }
    ok, problems = validate_output(bad_output, "A02")
    assert not ok
    assert any("duration_seconds" in p for p in problems)


def test_validator_accepts_unknown_source_on_creative_field():
    """A creative field (summary) with source='unknown' is allowed (LLM judgment)."""
    good_output = {
        "agent_id": "A01",
        "summary": {"value": "intake done", "source": "unknown"},  # creative; OK
    }
    ok, problems = validate_output(good_output, "A01")
    assert ok, problems


def test_all_synthetic_agents_pass():
    """Every synthetic agent produces output that passes schema + validator."""
    for agent_id in ["A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08", "A09", "A10", "A11"]:
        agent = get_agent(agent_id)
        # Provide minimal input for agents that need it.
        input_data = {}
        if agent_id == "A02":
            input_data = {"files": [{"file_path": "x.mp4", "sha256": "abc"}]}
        elif agent_id == "A03":
            input_data = {"media_inventory": [{"sha256": "abc"}]}
        elif agent_id == "A08":
            input_data = {"assets": [{"asset_ref": "x", "rights_state": "CLEARED"}]}
        result = agent.run(input_data)
        assert result.ok, f"{agent_id} failed: {result.error}"
