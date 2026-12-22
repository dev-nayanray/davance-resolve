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
    USES_AI = True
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

        # Phase 8: real frames of the verified main render, when there is one.
        video = input_data.get("render_file_path") or (input_data.get("render_metadata") or {}).get("file_path")
        if video and os.path.isfile(video):
            made = self._from_frames(input_data, video, project_name, project_slug, hook_text, thumbnails_root)
            if made is not None:
                return made

        # Phase L: use the LLM for the creative thumbnail concepts + text.
        llm_concepts: List[Dict[str, Any]] = []
        try:
            from app.ai.client import get_llm
            llm = get_llm()
            result = llm.structured(
                system_prompt=(
                    "You are the Thumbnail & Visual Design Agent. You produce exactly "
                    "3 thumbnail variations with distinct concepts + text. You pick "
                    "the concept, the text options, and the color palette."
                ),
                user_prompt=f"Project: {project_name}\nHook: {hook_text}\nAspect: {aspect}",
                output_model=A09Output,
                facts={"name": project_name, "aspect_ratio": aspect, "thumbnails_root": thumbnails_root, "hook_text": hook_text},
            )
            if result.ok and result.output:
                for t in result.output.thumbnails:
                    llm_concepts.append({
                        "variation_id": t.variation_id,
                        "concept": t.concept,
                        "text_options": t.text_options,
                        "palette": t.palette,
                    })
        except Exception:
            pass

        width, height = thumbnail_size_for_aspect(aspect)

        # Use the LLM's concepts if available, else the deterministic VARIATIONS.
        variations_to_use = llm_concepts if llm_concepts else [
            {"variation_id": v["id"], "concept": v["concept"], "text_options": v["text_options"], "palette": v["palette"]}
            for v in VARIATIONS
        ]

        thumbnails: List[Dict[str, Any]] = []
        for i, v in enumerate(variations_to_use[:3]):
            variation_id = v.get("variation_id", f"v{i+1}")
            file_path = os.path.join(thumbnails_root, f"{project_slug}_{variation_id}.jpg")
            text = v["text_options"][0] if v.get("text_options") else hook_text
            try:
                img = generate_thumbnail(
                    output_path=file_path,
                    prompt=f"thumbnail for {project_name}, {v['concept']}",
                    width=width,
                    height=height,
                    palette=v["palette"],
                    text=text,
                    seed=hashlib.md5(f"{project_slug}-{variation_id}".encode()).hexdigest().__hash__() & 0xFFFFFFFF,
                    provider="mock",
                )
                thumbnails.append(
                    {
                        "variation_id": variation_id,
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
                        "variation_id": variation_id,
                        "file_path": file_path,
                        "concept": v["concept"],
                        "text_options": v["text_options"],
                        "palette": v["palette"],
                        "aspect_ratio": aspect,
                        "error": f"generation failed: {exc!r}",
                    }
                )

        summary = f"Produced 3 thumbnail variations for {project_name} ({aspect}) on drawn backgrounds (no render to take frames from)."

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

    def _from_frames(self, input_data: Dict[str, Any], video: str, title: str, slug: str, hook: str,
                     out_dir: str) -> Dict[str, Any] | None:
        from app.graphics.thumbnails import avoid_windows, from_render

        brief = input_data.get("brief", {})
        shots = (input_data.get("editing_plan") or {}).get("shots") or []
        cuts, t = [], 0.0
        for shot in shots:
            try:
                t += float(shot["out_point_seconds"]) - float(shot["in_point_seconds"])
            except (KeyError, TypeError, ValueError):
                continue
            cuts.append(t)
        duration = float((input_data.get("render_metadata") or {}).get("duration_seconds") or t or 0.0)
        texts = [str(title).upper(), str(hook or title), str(brief.get("thumbnail_text") or title)]
        made = from_render(video, duration, texts, out_dir, slug, avoid_windows(input_data.get("fusion_plan")), cuts)
        thumbs = made.get("thumbnails") or []
        if len(thumbs) < 3:
            return None
        concepts = ["Title in capitals on the best-scored frame.", "The opening hook on the second frame.",
                    "The owner's thumbnail text (or the title) on the third frame."]
        rows = []
        for i, thumb in enumerate(thumbs):
            rows.append({
                "variation_id": thumb["variation_id"], "file_path": thumb["file_path"], "concept": concepts[i],
                "text_options": [thumb["text"]], "palette": ["#ffffff", "#080a10"], "aspect_ratio": "16:9",
                "width": 1280, "height": 720, "provider": "frame from the render", "model": None, "seed": None,
                "source_video": video, "source_seconds": thumb["source_seconds"], "score": thumb["score"],
                "measures": thumb["measures"], "checks": thumb["checks"],
            })
        warnings = [f"{r['variation_id']} is similar to another (not enough different frames)" for r, t in zip(rows, thumbs)
                    if t.get("similar_to_another")]
        warnings += [f"{r['variation_id']}: text needed a panel to reach 4.5:1 contrast" for r in rows if r["checks"]["panel_added"]]
        best = max(range(len(rows)), key=lambda i: rows[i]["score"])
        return {
            "agent_id": "A09",
            "schema_version": "0.1.0",
            "summary": (f"3 thumbnails from real frames of the render ({made['candidates']} frames scored on sharpness, "
                        "exposure, colour and faces)."),
            "warnings": warnings,
            "thumbnails": rows,
            "review_report": {"recommended": best, "reason": f"{rows[best]['variation_id']} has the best frame score "
                              f"({rows[best]['score']})", "variations_produced": 3, "weights": made["weights"],
                              "candidates": made["candidates"]},
        }
