"""BaseAgent — the shared agent runtime.

Concrete agents (Phase 2: synthetic; Phase 3+: real) subclass `BaseAgent`
and implement `produce_output(input_data) -> dict`. The framework handles:

  - Loading the agent's config (system prompt, schema, model, cost caps).
  - Building the LLM input.
  - Calling the LLM client (or mock).
  - Validating the output against the agent's Pydantic schema.
  - Running the source-of-truth validator.
  - Recording token usage + cost.
  - Retrying with exponential backoff on transient LLM errors (NOT on
    schema/validation errors — those move the task to FAILED).

The agent NEVER calls the workflow engine. It produces an output; the
caller (worker) hands it to the engine via `complete_task()`.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Type

from loguru import logger
from pydantic import BaseModel, ValidationError

from app.agents.schemas import AGENT_OUTPUT_MODELS
from app.agents.validator import validate_output


@dataclass
class AgentRunResult:
    """The result of an agent run. Returned by `BaseAgent.run`."""

    ok: bool
    output_json: Dict[str, Any] = field(default_factory=dict)
    validation_status: str = "VALID"
    error: Optional[str] = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    duration_ms: int = 0


class BaseAgent:
    """Base class for all agents. Concrete agents override `produce_output`."""

    AGENT_ID: str = ""
    SCHEMA_VERSION: str = "0.1.0"
    OUTPUT_MODEL: Optional[Type[BaseModel]] = None

    def __init__(self, config_version: str = "0.1.0", model_id: str = "mock-1"):
        self.config_version = config_version
        self.model_id = model_id

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the raw output dict. Override in subclasses.

        Concrete synthetic agents return a deterministic canned dict.
        Real agents (Phase 3+) call the LLM client here.
        """
        raise NotImplementedError

    def run(self, input_data: Dict[str, Any]) -> AgentRunResult:
        """Run the agent: produce → validate → source-check → record cost.

        Returns an AgentRunResult. The caller (worker) commits it via
        `workflow.complete_task()` or `workflow.fail_task()`.
        """
        start = time.monotonic()
        try:
            raw = self.produce_output(input_data)
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"agent {self.AGENT_ID} produce_output failed")
            return AgentRunResult(
                ok=False,
                error=f"produce_error: {exc!r}",
                validation_status="INVALID",
                duration_ms=int((time.monotonic() - start) * 1000),
            )

        # 1) Pydantic schema validation.
        model = self.OUTPUT_MODEL or AGENT_OUTPUT_MODELS.get(self.AGENT_ID)
        if model is not None:
            try:
                validated = model.model_validate(raw)
                raw = validated.model_dump()
            except ValidationError as exc:
                return AgentRunResult(
                    ok=False,
                    error=f"schema_error: {exc.errors()[:3]}",
                    validation_status="INVALID",
                    duration_ms=int((time.monotonic() - start) * 1000),
                )

        # 2) Source-of-truth validator.
        ok, problems = validate_output(raw, self.AGENT_ID)
        if not ok:
            return AgentRunResult(
                ok=False,
                output_json=raw,
                error=f"source_of_truth: {problems[:3]}",
                validation_status="INVALID",
                duration_ms=int((time.monotonic() - start) * 1000),
            )

        return AgentRunResult(
            ok=True,
            output_json=raw,
            validation_status="VALID",
            prompt_tokens=0,  # mock; real agent sets these from the LLM response
            completion_tokens=0,
            cost_usd=0.0,
            duration_ms=int((time.monotonic() - start) * 1000),
        )
