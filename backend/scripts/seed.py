"""Seed script — populate the 11 agent configs + a dev owner user.

Run with:  python -m scripts.seed

This is for dev/first-run only. In production, agent configs are managed
via the Agent Settings page (owner-only), and users are created by an admin.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth.password import hash_password
from app.db.base import SessionLocal, init_db
from app.db.models import AgentConfig, User, UserRole

# ─── 11 default agent configs (Phase 2: synthetic; Phase 3: real prompts) ──

AGENT_PROMPTS = {
    "A01": "You are the Davance Main Orchestrator. You never decide workflow state. You summarize progress and draft approval requests.",
    "A02": "You are the Footage Analysis Agent. Technical metadata comes ONLY from FFprobe. Scene cuts ONLY from PySceneDetect. Duplicates ONLY from pHash. Never invent metadata.",
    "A03": "You are the Editing & Storytelling Agent. Build the editing blueprint from A02's verified footage. Never invent shots not in the media inventory.",
    "A04": "You are the Color Grading Agent. Analyze proxy frames. Recommend LUTs and grading instructions. Never apply final grades without owner approval.",
    "A05": "You are the Fusion & Motion Graphics Agent. Design compositions. Verify templates in a test project before inserting into the live project.",
    "A06": "You are the Audio & Sound Design Agent. Loudness/true-peak come ONLY from pyloudnorm. Copyright-protected audio requires A08 clearance.",
    "A07": "You are the QC & Delivery Agent. Every QC value comes from a deterministic tool (FFprobe/FFmpeg/pyloudnorm/sha256). Never invent QC values.",
    "A08": "You are the Copyright & Content Rights Agent. Never declare CLEARED without a stored evidence file. Unknown licenses stay PENDING. No legal guarantee.",
    "A09": "You are the Thumbnail & Visual Design Agent. Produce exactly 3 thumbnail variations. Match each to the target platform's aspect ratio.",
    "A10": "You are the SEO & Content Optimization Agent. Unverified keyword volumes must be labeled Estimated/Unverified with a source. Never invent volumes.",
    "A11": "You are the Social Media & Distribution Agent. Prepare platform packages. Never publish without explicit owner Publish Approval. Manual delivery is a first-class path.",
}

AGENT_TOOLS = {
    "A01": [],
    "A02": ["ffprobe", "ffmpeg", "pyscenedetect", "phash", "whisper"],
    "A03": [],
    "A04": ["ffmpeg"],
    "A05": [],
    "A06": ["librosa", "pyloudnorm", "ffmpeg", "whisper"],
    "A07": ["ffprobe", "ffmpeg", "pyloudnorm", "sha256"],
    "A08": ["web_lookup"],
    "A09": ["image_generation", "pillow"],
    "A10": ["ffprobe", "web_lookup"],
    "A11": [],
}


def seed():
    init_db()
    db = SessionLocal()
    try:
        owner = db.query(User).filter(User.email == "owner@example.com").first()
        if owner is None:
            db.add(
                User(
                    email="owner@example.com",
                    role=UserRole.OWNER,
                    hashed_password=hash_password("changeme"),
                    display_name="Dev Owner",
                )
            )
            print("Created dev owner: owner@example.com / changeme")
        else:
            print(f"Owner already exists: {owner.email}")

        for agent_id, prompt in AGENT_PROMPTS.items():
            existing = (
                db.query(AgentConfig)
                .filter(AgentConfig.agent_id == agent_id, AgentConfig.version == "0.1.0")
                .first()
            )
            if existing is not None:
                existing.system_prompt = prompt
                existing.model_id = "mock-1"
                existing.tool_allow_list = {"tools": AGENT_TOOLS[agent_id]}
                existing.permission_scope = {"read": ["projects", "tasks"], "write": ["agent_outputs"]}
                existing.retry_policy = {"max_retries": 3, "backoff": "exponential"}
                existing.is_active = True
                print(f"Updated agent config: {agent_id}")
            else:
                db.add(
                    AgentConfig(
                        agent_id=agent_id,
                        version="0.1.0",
                        system_prompt=prompt,
                        schema_version="0.1.0",
                        model_id="mock-1",
                        max_tokens=2048,
                        temperature=0.2,
                        tool_allow_list={"tools": AGENT_TOOLS[agent_id]},
                        permission_scope={"read": ["projects", "tasks"], "write": ["agent_outputs"]},
                        cost_cap_per_run_usd=0.50,
                        cost_cap_per_project_usd=20.00,
                        retry_policy={"max_retries": 3, "backoff": "exponential"},
                        is_active=True,
                    )
                )
                print(f"Created agent config: {agent_id}")

        db.commit()
        print("\nSeed complete.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
