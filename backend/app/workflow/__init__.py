"""Workflow engine package — deterministic state machine, gates, reaper.

The workflow engine is the ONLY component that transitions task state. The
LLM never decides workflow state. `advance(project_id)` reads the project's
task graph, finds tasks whose dependencies are SUCCEEDED and whose approval
gates are satisfied, and transitions them forward deterministically.
"""
