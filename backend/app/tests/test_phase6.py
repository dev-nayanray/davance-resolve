"""Phase 6 tests — Thumbnail, SEO, Social Publishing.

Tests:
  - Image-gen helper: produces a real JPEG file at the requested aspect ratio.
  - A09 real agent: produces EXACTLY 3 thumbnail variations (schema-enforced
    min_length=3, max_length=3); each variation has a distinct concept +
    palette + provenance.
  - A10 real agent: produces titles, description, tags, hashtags, chapters;
    chapters have VERIFIED timecodes from A03; keyword volumes are labeled
    Estimated (source: web_lookup); the source-of-truth validator accepts
    the output.
  - A11 real agent: produces 3 platform packages (YouTube, Facebook,
    Instagram) + a manual delivery zip; the zip contains the video,
    thumbnail, per-platform metadata.json, and a README.md.
  - Manual delivery zip: a real zip file with the expected contents.
  - PublisherWorker platforms stubs: return 'platform-API-not-configured'
    when credentials are missing (Phase 6 default).
  - End-to-end: A09 → A10 → A11; the source-of-truth validator accepts
    every output.
"""
from __future__ import annotations

import json
import os
import tempfile
import zipfile
from pathlib import Path

import pytest

from app.media.image_gen import generate_thumbnail, thumbnail_size_for_aspect
from app.agents.a09_real import A09Real
from app.agents.a10_real import A10Real
from app.agents.a11_real import A11Real
from app.agents.a08_real import A08Real
from app.agents.a02_real import A02Real
from app.agents.a03_real import A03Real
from app.agents.validator import validate_output
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


# ─── Image generation helper ───────────────────────────────────────────────


def test_generate_thumbnail_produces_real_jpeg():
    """generate_thumbnail produces a real JPEG file at the requested size."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "test.jpg")
        img = generate_thumbnail(
            output_path=out,
            prompt="test thumbnail",
            width=1280,
            height=720,
            palette=["#0f172a", "#3b82f6", "#ffffff"],
            text="TEST",
            seed=42,
        )
        assert os.path.isfile(out)
        assert os.path.getsize(out) > 1000  # a real JPEG is > 1KB
        assert img.width == 1280
        assert img.height == 720
        assert img.provider == "mock"
        assert img.seed == 42


def test_thumbnail_size_for_aspect():
    """thumbnail_size_for_aspect returns the right dimensions per aspect."""
    assert thumbnail_size_for_aspect("16:9") == (1280, 720)
    assert thumbnail_size_for_aspect("9:16") == (720, 1280)
    assert thumbnail_size_for_aspect("1:1") == (1080, 1080)
    # Unknown aspect → default 16:9.
    assert thumbnail_size_for_aspect("21:9") == (1280, 720)


# ─── Real A09 agent ────────────────────────────────────────────────────────


def test_a09_real_produces_exactly_three_thumbnails():
    """A09 produces EXACTLY 3 thumbnail variations (schema-enforced)."""
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "Test Video", "slug": "test-video", "aspect_ratio": "16:9", "type": "youtube_essay"},
            "editing_plan": {"editing_blueprint": {"hook_text": "Watch This!"}},
            "thumbnails_root": tmp,
        })
    assert result.ok, f"A09 failed: {result.error}"
    assert result.validation_status == "VALID"
    assert len(result.output_json["thumbnails"]) == 3
    # Each thumbnail is a real file with distinct concept + palette.
    seen_concepts = set()
    seen_palettes = set()
    for t in result.output_json["thumbnails"]:
        assert t["variation_id"] in {"v1", "v2", "v3"}
        assert t["concept"] not in seen_concepts
        seen_concepts.add(t["concept"])
        assert tuple(t["palette"]) not in seen_palettes
        seen_palettes.add(tuple(t["palette"]))


def test_a09_real_thumbnails_are_real_files():
    """A09's thumbnail files are real JPEGs on disk."""
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "Test", "slug": "test", "aspect_ratio": "16:9", "type": "youtube_essay"},
            "editing_plan": {},
            "thumbnails_root": tmp,
        })
        assert result.ok
        for t in result.output_json["thumbnails"]:
            assert os.path.isfile(t["file_path"])
            assert os.path.getsize(t["file_path"]) > 1000


def test_a09_real_vertical_aspect_ratio():
    """A09 produces vertical thumbnails when the aspect ratio is 9:16."""
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "Short Test", "slug": "short-test", "aspect_ratio": "9:16", "type": "short"},
            "editing_plan": {},
            "thumbnails_root": tmp,
        })
        assert result.ok
        for t in result.output_json["thumbnails"]:
            # Vertical thumbnails: width < height.
            assert t["width"] < t["height"]


# ─── Real A10 SEO agent ───────────────────────────────────────────────────


def test_a10_real_produces_valid_seo_package():
    """A10 produces titles, description, tags, hashtags, chapters, keywords."""
    a10 = A10Real()
    result = a10.run({
        "brief": {"name": "My Video Essay", "type": "youtube_essay"},
        "editing_plan": {
            "scene_timing": {"opening": 15.0, "main": 120.0, "closing": 45.0},
            "timeline_structure": {"total_duration_seconds": 180.0},
        },
    })
    assert result.ok, f"A10 failed: {result.error}"
    assert result.validation_status == "VALID"
    assert len(result.output_json["titles"]) >= 2
    assert result.output_json["description"]
    assert len(result.output_json["tags"]) > 0
    assert len(result.output_json["hashtags"]) > 0
    # Chapters come from verified timecodes (from A03's scene_timing).
    chapters = result.output_json["chapters"]
    assert len(chapters) == 3
    assert chapters[0]["start_seconds"] == 0
    assert chapters[-1]["end_seconds"] == 180.0


def test_a10_real_keyword_volumes_are_labeled_estimated():
    """A10's keyword search volumes are labeled 'Estimated' (not invented).

    The hard rule: the LLM never invents search volumes. A10 marks every
    volume as Estimated with a source citation (source: web_lookup, detail
    mentions 'Estimated' and 'verify with a real keyword tool').
    """
    a10 = A10Real()
    result = a10.run({"brief": {"name": "Test", "type": "youtube_essay"}})
    assert result.ok
    for kw in result.output_json["keywords"]:
        sv = kw["search_volume"]
        assert sv["source"] == "web_lookup"
        assert "estimated" in (sv["detail"] or "").lower() or "unverified" in (sv["detail"] or "").lower()


def test_a10_real_chapters_use_verified_timecodes():
    """A10's chapters use timecodes from A03's scene_timing (never invented)."""
    a10 = A10Real()
    # With scene_timing provided.
    result = a10.run({
        "brief": {"name": "Test", "type": "youtube_essay"},
        "editing_plan": {"scene_timing": {"opening": 10.0, "main": 100.0, "closing": 30.0}},
    })
    assert result.ok
    chapters = result.output_json["chapters"]
    # The opening chapter ends at 10s (matching A03's opening).
    assert chapters[0]["end_seconds"] == 10.0
    # The main chapter ends at 110s (10 + 100).
    assert chapters[1]["end_seconds"] == 110.0
    # The closing chapter ends at 140s (10 + 100 + 30).
    assert chapters[2]["end_seconds"] == 140.0


def test_a10_real_fallback_chapters_when_no_scene_timing():
    """A10 falls back to 3 equal chapters when scene_timing is missing."""
    a10 = A10Real()
    result = a10.run({
        "brief": {"name": "Test", "type": "youtube_essay"},
        "editing_plan": {"timeline_structure": {"total_duration_seconds": 90.0}},
    })
    assert result.ok
    chapters = result.output_json["chapters"]
    assert len(chapters) == 3
    # Three equal chapters of 30s each.
    assert abs(chapters[0]["end_seconds"] - 30.0) < 0.1


# ─── Real A11 Social agent ────────────────────────────────────────────────


def test_a11_real_produces_three_platform_packages():
    """A11 produces 3 platform packages: YouTube, Facebook, Instagram."""
    a11 = A11Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a11.run({
            "brief": {"name": "Test", "slug": "test"},
            "seo_package": {
                "titles": ["Test Title"],
                "description": "Test description",
                "tags": ["tag1", "tag2"],
                "hashtags": ["#test"],
            },
            "thumbnails": [{"file_path": "/tmp/thumb.jpg"}],
            "render_file_path": "/tmp/render.mp4",
            "seo_package_root": tmp,
        })
    assert result.ok, f"A11 failed: {result.error}"
    assert result.validation_status == "VALID"
    platforms = {p["platform"] for p in result.output_json["platform_packages"]}
    assert platforms == {"youtube", "facebook", "instagram"}


def test_a11_real_produces_manual_delivery_zip():
    """A11 produces a manual delivery zip with the expected contents."""
    a11 = A11Real()
    with tempfile.TemporaryDirectory() as tmp:
        # Create a fake render file + thumbnail so the zip includes them.
        render_path = os.path.join(tmp, "render.mp4")
        thumb_path = os.path.join(tmp, "thumb.jpg")
        with open(render_path, "wb") as f:
            f.write(b"fake video")
        with open(thumb_path, "wb") as f:
            f.write(b"fake thumbnail")
        seo_root = os.path.join(tmp, "seo_package")
        result = a11.run({
            "brief": {"name": "Test", "slug": "test"},
            "seo_package": {
                "titles": ["Test Title"],
                "description": "Test description",
                "tags": ["tag1"],
                "hashtags": ["#test"],
            },
            "thumbnails": [{"file_path": thumb_path}],
            "render_file_path": render_path,
            "seo_package_root": seo_root,
        })
        assert result.ok
        manual_path = result.output_json["manual_delivery_path"]
        assert os.path.isfile(manual_path)
        # Verify the zip contents.
        with zipfile.ZipFile(manual_path, "r") as zf:
            names = zf.namelist()
            assert "render.mp4" in names
            assert "thumbnail_thumb.jpg" in names
            assert "metadata_youtube.json" in names
            assert "metadata_facebook.json" in names
            assert "metadata_instagram.json" in names
            assert "README.md" in names
            # The README has platform-specific instructions.
            readme = zf.read("README.md").decode()
            assert "YouTube" in readme
            assert "Facebook" in readme
            assert "Instagram" in readme


def test_a11_real_youtube_package_has_thumbnail_ref():
    """A11's YouTube package references the thumbnail (YouTube requires one)."""
    a11 = A11Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a11.run({
            "brief": {"name": "Test", "slug": "test"},
            "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
            "thumbnails": [{"file_path": "/tmp/thumb.jpg"}],
            "render_file_path": "/tmp/r.mp4",
            "seo_package_root": tmp,
        })
    assert result.ok
    yt = next((p for p in result.output_json["platform_packages"] if p["platform"] == "youtube"), None)
    assert yt is not None
    assert yt["thumbnail_ref"] == "/tmp/thumb.jpg"
    # Facebook doesn't require a thumbnail.
    fb = next((p for p in result.output_json["platform_packages"] if p["platform"] == "facebook"), None)
    assert fb is not None
    assert fb["thumbnail_ref"] is None


# ─── PublisherWorker platform stubs ──────────────────────────────────────


def test_publisher_worker_stubs_return_not_configured():
    """The PublisherWorker platform stubs return 'not configured' without creds."""
    # Ensure no platform credentials are set (the test env should not have them).
    import os
    for key in ("YOUTUBE_CLIENT_ID", "FACEBOOK_APP_ID", "INSTAGRAM_BUSINESS_ACCOUNT_ID"):
        os.environ.pop(key, None)
    # Add publisher_worker to the path.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "publisher_worker"))
    from worker.platforms import publish_to_youtube, publish_to_facebook, publish_to_instagram

    yt = publish_to_youtube({}, "/tmp/render.mp4", "/tmp/thumb.jpg")
    assert not yt.ok
    assert "not-configured" in (yt.error or "") or "not yet implemented" in (yt.error or "")

    fb = publish_to_facebook({}, "/tmp/render.mp4")
    assert not fb.ok
    assert "not-configured" in (fb.error or "") or "not yet implemented" in (fb.error or "")

    ig = publish_to_instagram({}, "/tmp/render.mp4")
    assert not ig.ok
    assert "not-configured" in (ig.error or "") or "not yet implemented" in (ig.error or "")


# ─── End-to-end: A02 → A03 → A09 → A10 → A11 ──────────────────────────────


def test_end_to_end_a09_to_a11_with_validator():
    """The Phase 6 chain: A09 → A10 → A11; the source-of-truth validator
    accepts every output."""
    with tempfile.TemporaryDirectory() as tmp:
        # A02 → A03 (real footage analysis + editing plan).
        a02 = A02Real()
        a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": "abc"}]})
        assert a02_result.ok, a02_result.error
        a03 = A03Real()
        a03_result = a03.run({"media_inventory": a02_result.output_json["media_inventory"]})
        assert a03_result.ok, a03_result.error

        # A09 (thumbnails).
        thumbnails_root = os.path.join(tmp, "10_Thumbnails")
        a09 = A09Real()
        a09_result = a09.run({
            "brief": {"name": "E2E Test", "slug": "e2e-test", "aspect_ratio": "16:9", "type": "youtube_essay"},
            "editing_plan": a03_result.output_json,
            "thumbnails_root": thumbnails_root,
        })
        assert a09_result.ok, a09_result.error

        # A10 (SEO).
        a10 = A10Real()
        a10_result = a10.run({
            "brief": {"name": "E2E Test", "type": "youtube_essay"},
            "editing_plan": a03_result.output_json,
        })
        assert a10_result.ok, a10_result.error

        # A11 (platform packages + manual delivery).
        seo_root = os.path.join(tmp, "11_SEO_Package")
        a11 = A11Real()
        a11_result = a11.run({
            "brief": {"name": "E2E Test", "slug": "e2e-test"},
            "seo_package": a10_result.output_json,
            "thumbnails": a09_result.output_json["thumbnails"],
            "render_file_path": "/tmp/render.mp4",
            "seo_package_root": seo_root,
        })
        assert a11_result.ok, a11_result.error

        # The source-of-truth validator accepts every output.
        for agent_id, output in [("A09", a09_result), ("A10", a10_result), ("A11", a11_result)]:
            ok, problems = validate_output(output.output_json, agent_id)
            assert ok, f"{agent_id} failed source-of-truth: {problems[:3]}"

        # 3 thumbnails produced, 3 platform packages, manual delivery zip exists.
        assert len(a09_result.output_json["thumbnails"]) == 3
        assert len(a11_result.output_json["platform_packages"]) == 3
        assert os.path.isfile(a11_result.output_json["manual_delivery_path"])


# ─── Gap G: AI-content disclosure flag ────────────────────────────────────


def test_a11_sets_ai_disclosure_when_a08_marks_ai_generated():
    """Gap G: A11 sets the AI-content disclosure flag when A08 marks an asset AI-generated."""
    a11 = A11Real()
    result = a11.run({
        "brief": {"name": "AI Test", "slug": "ai-test"},
        "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
        "thumbnails": [{"file_path": "/tmp/t.jpg"}],
        "render_file_path": "/tmp/r.mp4",
        "seo_package_root": "/tmp/davance_seo_ai_test",
        # A08 rights report with an AI-generated asset.
        "rights_report": [{"asset_ref": "06_AI_Assets/avatar.mp4", "rights_state": "CLEARED", "ai_generated": True}],
    })
    assert result.ok, result.error
    for pkg in result.output_json["platform_packages"]:
        assert pkg["ai_content_disclosure"] is not None
        if pkg["platform"] == "youtube":
            assert pkg["ai_content_disclosure"] == "self_disclosure_altered_content"
        else:
            assert pkg["ai_content_disclosure"] == "ai_generated_content_label"


def test_a11_no_disclosure_when_no_ai_generated_assets():
    """Gap G: A11 does NOT set the disclosure flag when no assets are AI-generated."""
    a11 = A11Real()
    result = a11.run({
        "brief": {"name": "No AI", "slug": "no-ai"},
        "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
        "thumbnails": [{"file_path": "/tmp/t.jpg"}],
        "render_file_path": "/tmp/r.mp4",
        "seo_package_root": "/tmp/davance_seo_no_ai_test",
        "rights_report": [{"asset_ref": "02_Raw_Footage/clip.mp4", "rights_state": "CLEARED", "ai_generated": False}],
    })
    assert result.ok
    for pkg in result.output_json["platform_packages"]:
        assert pkg["ai_content_disclosure"] is None


def test_a08_marks_ai_assets_folder_as_ai_generated():
    """Gap G: A08 marks assets in 06_AI_Assets as ai_generated=True."""
    a08 = A08Real()
    result = a08.run({
        "assets": [{"asset_ref": "06_AI_Assets/avatar.mp4", "license_type": "owner-owned", "evidence_pointer": None}],
        "project_root": "",
    })
    assert result.ok
    assert result.output_json["rights_report"][0]["ai_generated"] is True

    # A non-AI asset is not marked.
    result2 = a08.run({
        "assets": [{"asset_ref": "02_Raw_Footage/clip.mp4", "license_type": "owner-owned", "evidence_pointer": None}],
        "project_root": "",
    })
    assert result2.ok
    assert result2.output_json["rights_report"][0]["ai_generated"] is False
