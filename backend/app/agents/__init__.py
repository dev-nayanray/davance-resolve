"""Shared agent framework — 11 configurable roles on one AI infrastructure.

Each agent is a *configuration* (system prompt + input/output schema + tool
allow-list + permission scope), not a separate AI model. The framework:

  - Loads the agent's config (system prompt, schema, model, cost caps).
  - Builds the LLM input from the project state + agent inputs.
  - Calls the LLM client (mock in Phase 2; real provider in Phase 3).
  - Validates the output against the agent's Pydantic schema.
  - Enforces the source-of-truth rule: every "fact" field must carry a
    `source` provenance; unverified values are rejected.
  - Records token usage + cost in agent_outputs.
  - Wraps the call in retry with exponential backoff.

The LLM NEVER decides workflow state. The framework produces an output; the
workflow engine decides what to do with it.
"""
