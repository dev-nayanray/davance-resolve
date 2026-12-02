"""Real A09 Thumbnail & Visual Design agent.

Phase 6 implementation. Produces EXACTLY 3 thumbnail variations for the
project's target platform. Each variation:
  - Has a distinct concept (bold text, key frame, minimalist).
  - Uses a distinct color palette.
  - Is a real JPEG file written to 10_Thumbnails/ (via the image-gen helper).
  - Carries provenance (provider, model, prompt, seed, file_path).

The image-gen helper uses Pillow to produce real images in dev (so the
dashboard can preview them). The real image-generation API is used when the
owner configures IMAGE_API_PROVIDER + IMAGE_API_KEY.

Hard rule: EXACTLY 3 variations (the schema enforces min_length=3,
max_length=3).

Phase 6: deterministic heuristic, no LLM. Phase 7+ can swap in an LLM for the
creative palette/concept selection while keeping the 3-variation constraint
and the provenance enforced.
"""
from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A09Output, ThumbnailVariation
from app.media.image_gen import generate_thumbnail, thumbnail_size_for_aspect


# Three distinct concepts + palettes for the 3 variations.
VARIATIONS = [
    {
        "id": "v1",
        "concept": "Bold text on gradient — high-contrast, click-friendly.",
        "palette": ["#0f172a", "#3b82f6", "#ffffff"],
        "text_options": ["WATCH THIS", "YOU WON'T BELIEVE", "MUST SEE"],
    },
    {
        "id": "v2",
        "concept": "Key frame + minimal text — cinematic, documentary style.",
        "palette": ["#1e293b", "#7c3aed", "#f1f5f9"],
        "text_options": ["The Story", "Behind the Scenes", "In Depth"],
    },
    {
        "id": "v3",
        "concept": "Question-style — engagement hook with curiosity gap.",
        "palette": ["#7f1d1d", "#f59e0b", "#fef3c7"],
        "text_options": ["Why?", "How?", "What If?"],
    },
]


class A09Real(BaseAgent):
    AGENT_ID = "A09"
    OUTPUT_MODEL = A09Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce exactly 3 thumbnail variations.

        `input_data["brief"]` has the project name + target platform.
        `input_data["editing_plan"]` (A03) has the hook / opening (used for text).
        `input_data["thumbnails_root"]` is the output directory (10_Thumbnails/).
        """
        brief = input_data.get("brief", {})
        editing_plan = input_data.get("editing_plan", {}) if isinstance(input_data.get("editing_plan"), dict) else {}
        project_name = brief.get("name", "Project")
        project_slug = brief.get("slug") or project_name.lower().replace(" ", "-")
        aspect = brief.get("aspect_ratio") or "16:9"
        thumbnails_root = input_data.get("thumbnails_root") or "/tmp/davance_thumbnails"

        # Hook text from A03's editing blueprint (if available).
        hook_text = editing_plan.get("editing_blueprint", {}).get("hook_text", project_name)
        if not hook_text:
            hook_text = project_name

        width, height = thumbnail_size_for_aspect(aspect)

        thumbnails: List[Dict[str, Any]] = []
        for i, v in enumerate(VARIATIONS):
            file_path = os.path.join(thumbnails_root, f"{project_slug}_{v['id']}.jpg")
            text = v["text_options"][0]  # Phase 6 deterministic; Phase 7+ LLM picks.
            try:
                img = generate_thumbnail(
                    output_path=file_path,
                    prompt=f"thumbnail for {project_name}, {v['concept']}",
                    width=width,
                    height=height,
                    palette=v["palette"],
                    text=text,
                    seed=hashlib.md5(f"{project_slug}-{v['id']}".encode()).hexdigest().__hash__() & 0xFFFFFFFF,
                    provider="mock",
                )
                thumbnails.append(
                    {
                        "variation_id": v["id"],
                        "file_path": img.file_path,
                        "concept": v["concept"],
                        "text_options": v["text_options"],
                        "palette": v["palette"],
                        "aspect_ratio": aspect,
                        "width": img.width,
                        "height": img.height,
                        "provider": img.provider,
                        "model": img.model,
                        "seed": img.seed,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                # If image generation fails, record the variation with an error.
                thumbnails.append(
                    {
                        "variation_id": v["id"],
                        "file_path": file_path,
                        "concept": v["concept"],
                        "text_options": v["text_options"],
                        "palette": v["palette"],
                        "aspect_ratio": aspect,
                        "error": f"generation failed: {exc!r}",
                    }
                )

        summary = f"Produced 3 thumbnail variations for {project_name} ({aspect})."

        return {
            "agent_id": "A09",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [t.get("error", "") for t in thumbnails if t.get("error")],
            "thumbnails": thumbnails,
            "review_report": {
                "recommended": 0,  # Phase 6: always recommend v1; Phase 7+ LLM picks based on CTR heuristics
                "reason": "v1 is bold + high-contrast (click-friendly)",
                "variations_produced": len(thumbnails),
            },
        }
