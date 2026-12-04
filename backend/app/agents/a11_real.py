"""Real A11 Social Media & Distribution agent.

Phase 6 implementation. Produces platform-specific publishing packages for:
  - YouTube (Data API v3 metadata)
  - Facebook (Graph API metadata)
  - Instagram (Graph API metadata for business accounts)

Each package contains: title, description, tags, hashtags, category,
thumbnail_ref, video_file_ref. A11 has NO platform API access — it only
PREPARES packages. The PublisherWorker (a separate service) is the ONLY
component with platform credentials and is gated by Publish Approval.

Hard rules (from the system prompt):
  - Keep package approval SEPARATE from publish approval.
  - Support manual delivery when platform API access is unavailable.
  - Publishing must never happen without explicit owner approval.
  - Store platform credentials securely and use them only inside the
    authorized publisher worker.

A11 also produces a MANUAL DELIVERY package: a zipped folder containing
the video, thumbnail, metadata (title, description, tags, hashtags, chapters),
and a README with platform-specific upload instructions. The manual delivery
path satisfies Gate B even if platform API credentials are unavailable.

Phase 6: deterministic heuristic, no LLM. Phase 7+ can swap in an LLM for the
per-platform caption rewriting while keeping the manual-delivery path.
"""
from __future__ import annotations

import os
import zipfile
from typing import Any, Dict, List, Optional

from app.agents.base import BaseAgent
from app.agents.schemas import A11Output


# Per-platform package templates.
PLATFORM_TEMPLATES = {
    "youtube": {
        "max_title_length": 100,
        "max_description_length": 5000,
        "max_tags": 500,  # total characters
        "category": "Education",
        "requires_thumbnail": True,
    },
    "facebook": {
        "max_title_length": 100,  # FB doesn't show titles for video posts; mostly ignored
        "max_description_length": 5000,
        "max_tags": 0,  # FB doesn't use tags; hashtags go in the description
        "category": None,
        "requires_thumbnail": False,
    },
    "instagram": {
        "max_title_length": 0,  # IG doesn't have titles; first line of caption acts as one
        "max_description_length": 2200,  # IG caption limit
        "max_tags": 0,
        "category": None,
        "requires_thumbnail": True,
    },
}


def _truncate(text: str, max_len: int) -> str:
    """Truncate text to max_len with an ellipsis."""
    if max_len <= 0 or len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def _build_manual_delivery(
    project_slug: str,
    platform_packages: List[Dict[str, Any]],
    render_file_path: str,
    thumbnail_path: str,
    output_root: str,
) -> str:
    """Build a manual-delivery zip in 11_SEO_Package/.

    The zip contains:
      - the rendered video file (copied in)
      - the thumbnail (copied in)
      - a metadata.json per platform (title, description, tags, hashtags, chapters)
      - a README.md with platform-specific upload instructions

    Returns the path to the zip file. The owner can download this and upload
    manually when platform API access is unavailable.
    """
    os.makedirs(output_root, exist_ok=True)
    zip_path = os.path.join(output_root, f"{project_slug}_manual_delivery.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # Add the video (if it exists).
        if render_file_path and os.path.isfile(render_file_path):
            zf.write(render_file_path, arcname=os.path.basename(render_file_path))
        # Add the thumbnail (if it exists).
        if thumbnail_path and os.path.isfile(thumbnail_path):
            zf.write(thumbnail_path, arcname=f"thumbnail_{os.path.basename(thumbnail_path)}")
        # Per-platform metadata.
        for pkg in platform_packages:
            platform = pkg.get("platform", "unknown")
            metadata = {
                "title": pkg.get("title", ""),
                "description": pkg.get("description", ""),
                "tags": pkg.get("tags", []),
                "hashtags": pkg.get("hashtags", []),
                "category": pkg.get("category"),
            }
            import json
            zf.writestr(f"metadata_{platform}.json", json.dumps(metadata, indent=2))
        # README with platform-specific upload instructions.
        readme = _manual_delivery_readme(project_slug, platform_packages)
        zf.writestr("README.md", readme)
    return zip_path


def _platform_instructions(platform: str, video_file_path: str, thumbnail_path: Optional[str] = None) -> str:
    """Generate platform-specific publishing instructions for the manual delivery path."""
    if platform == "youtube":
        return (
            f"YouTube upload instructions:\n"
            f"1. Go to https://studio.youtube.com/upload\n"
            f"2. Upload: {os.path.basename(video_file_path)}\n"
            f"3. Title + description from metadata_youtube.json\n"
            f"4. Tags from metadata_youtube.json\n"
            f"5. Category: Education\n"
            f"6. Thumbnail: {os.path.basename(thumbnail_path) if thumbnail_path else 'select from suggestions'}\n"
            f"7. Set chapters in the description\n"
            f"8. Set AI content disclosure if applicable\n"
        )
    elif platform == "facebook":
        return (
            f"Facebook upload instructions:\n"
            f"1. Go to your Facebook Page → Create Post → Photo/Video\n"
            f"2. Upload: {os.path.basename(video_file_path)}\n"
            f"3. Caption from metadata_facebook.json\n"
            f"4. Set AI content label if applicable\n"
        )
    elif platform == "instagram":
        return (
            f"Instagram upload instructions:\n"
            f"1. Go to Instagram → Create Reel/Post\n"
            f"2. Upload: {os.path.basename(video_file_path)}\n"
            f"3. Caption from metadata_instagram.json\n"
            f"4. Set AI content label if applicable\n"
            f"Note: Instagram Graph API requires a public URL for local files.\n"
        )
    return ""


def _manual_delivery_readme(project_slug: str, platform_packages: List[Dict[str, Any]]) -> str:
    """Build the README.md for the manual delivery zip."""
    lines = [
        "",
        "## Contents",
        "",
        "- `*.mp4` / `*.mov` — the rendered video file(s)",
        "- `thumbnail_*.jpg` — the selected thumbnail",
        "- `metadata_<platform>.json` — title, description, tags, hashtags per platform",
        "",
        "## Upload instructions",
        "",
    ]
    for pkg in platform_packages:
        platform = pkg.get("platform", "unknown")
        # Display name with proper capitalization (YouTube, Facebook, Instagram).
        display_names = {"youtube": "YouTube", "facebook": "Facebook", "instagram": "Instagram"}
        display = display_names.get(platform, platform.title())
        lines.append(f"### {display}")
        lines.append("")
        if platform == "youtube":
            lines += [
                "1. Go to https://studio.youtube.com/upload",
                "2. Drag the video file in.",
                "3. Copy the title from `metadata_youtube.json`.",
                "4. Copy the description from `metadata_youtube.json`.",
                "5. Add the tags (comma-separated) from `metadata_youtube.json`.",
                "6. Set the category to Education.",
                "7. Upload `thumbnail_*.jpg` as the custom thumbnail.",
                "8. Set chapters in the description using the timecodes.",
                "",
            ]
        elif platform == "facebook":
            lines += [
                "1. Go to https://www.facebook.com/ (your Page, not personal account)",
                "2. Click 'Create post' → 'Photo/Video'.",
                "3. Upload the video file.",
                "4. Copy the description from `metadata_facebook.json` (hashtags included).",
                "5. Publish.",
                "",
            ]
        elif platform == "instagram":
            lines += [
                "1. Go to https://www.instagram.com/ (business account).",
                "2. Create a Reel / Feed post.",
                "3. Upload the video file.",
                "4. Copy the caption (first line = title, rest = description) from `metadata_instagram.json`.",
                "5. Add the hashtags from `metadata_instagram.json`.",
                "6. Publish.",
                "",
            ]
    lines += [
        "## Notes",
        "",
        "- Every technical value in this package (duration, resolution, codec, loudness) was produced by a deterministic tool.",
        "- The owner has final creative and publishing control.",
    ]
    return "\n".join(lines)


class A11Real(BaseAgent):
    AGENT_ID = "A11"
    OUTPUT_MODEL = A11Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the 3 platform packages + a manual delivery zip.

        `input_data["brief"]` has the project name + slug.
        `input_data["seo_package"]` (A10) has the titles, description, tags, hashtags, chapters.
        `input_data["thumbnails"]` (A09) has the 3 thumbnail variations.
        `input_data["render_file_path"]` is the approved render's file path.
        `input_data["seo_package_root"]` is the output directory (11_SEO_Package/).
        """
        brief = input_data.get("brief", {})
        seo_package = input_data.get("seo_package", {}) if isinstance(input_data.get("seo_package"), dict) else {}
        thumbnails = input_data.get("thumbnails", []) if isinstance(input_data.get("thumbnails"), list) else []
        render_file_path = input_data.get("render_file_path", "")
        seo_package_root = input_data.get("seo_package_root") or "/tmp/davance_seo_package"
        # Gap G: read the A08 rights report to check for AI-generated assets.
        rights_report = input_data.get("rights_report", []) if isinstance(input_data.get("rights_report"), list) else []

        project_slug = brief.get("slug") or (brief.get("name", "project").lower().replace(" ", "-"))

        # Gap G: if any asset in the rights report is AI-generated, set the
        # AI-content disclosure flag for each platform.
        ai_generated_present = any(r.get("ai_generated", False) for r in rights_report)

        # Pick the first title + description + tags + hashtags from A10.
        titles = seo_package.get("titles", [])
        description = seo_package.get("description", "")
        tags = seo_package.get("tags", [])
        hashtags = seo_package.get("hashtags", [])
        title = titles[0] if titles else (brief.get("name", "Untitled"))

        # Pick the first thumbnail (the owner can change the selection in the
        # Package Approval step).
        thumbnail_ref = thumbnails[0]["file_path"] if thumbnails else None

        platform_packages: List[Dict[str, Any]] = []
        for platform, template in PLATFORM_TEMPLATES.items():
            # Gap G: set the AI-content disclosure flag per platform.
            disclosure = None
            if ai_generated_present:
                if platform == "youtube":
                    disclosure = "self_disclosure_altered_content"
                elif platform in {"facebook", "instagram"}:
                    disclosure = "ai_generated_content_label"
            pkg = {
                "platform": platform,
                "title": _truncate(title, template["max_title_length"]),
                "description": _truncate(description, template["max_description_length"]),
                "tags": tags[: template["max_tags"]] if template["max_tags"] > 0 else [],
                "hashtags": hashtags,
                "category": template["category"],
                "thumbnail_ref": thumbnail_ref if template["requires_thumbnail"] else None,
                "video_file_ref": render_file_path,
                # Gap G: AI-content disclosure flag (set when A08 marks any asset AI-generated).
                "ai_content_disclosure": disclosure,
                # Task 07: Platform-specific publishing instructions.
                "publishing_instructions": _platform_instructions(platform, render_file_path, thumbnail_ref),
                # Task 07: Aspect ratio for platform-specific format selection.
                "aspect_ratio": brief.get("aspect_ratio", "16:9") if platform == "youtube" else "9:16" if platform == "instagram" else "16:9",
            }
            platform_packages.append(pkg)

        # Build the manual delivery zip.
        manual_path = _build_manual_delivery(
            project_slug=project_slug,
            platform_packages=platform_packages,
            render_file_path=render_file_path,
            thumbnail_path=thumbnail_ref or "",
            output_root=seo_package_root,
        )

        summary = (
            f"Prepared 3 platform packages (YouTube, Facebook, Instagram) + a manual delivery zip. "
            f"A11 has NO platform API access — the PublisherWorker (separate) is the only component "
            f"with credentials and is gated by Publish Approval."
        )

        return {
            "agent_id": "A11",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [
                "manual delivery path available — use this if platform API credentials are not configured"
            ],
            "platform_packages": platform_packages,
            "manual_delivery_path": manual_path,
            "publishing_checklist": {
                "package_approval_pending": True,
                "publish_approval_pending": True,
                "publisher_worker_enabled": False,  # Phase 6: disabled until platform creds are configured
                "manual_delivery_ready": True,
            },
        }
