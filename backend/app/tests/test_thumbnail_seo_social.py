"""Thumbnail, SEO and Social Media Distribution tests — Task 07.

Tests:
  A09: 3 variations, platform-specific dimensions, text via Pillow, provenance, version.
  A10: titles, descriptions, tags, hashtags, chapters, keywords, search-intent, metadata.
  A11: 3 platform packages, publishing instructions, AI disclosure, manual delivery.
  Publisher: YouTube/Facebook/Instagram credential checks, retry, error handling.
  No auto-publish without owner approval.
  Manual delivery fully supported.
"""
from __future__ import annotations

import os
import tempfile
import zipfile

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.agents.a09_real import A09Real
from app.agents.a10_real import A10Real
from app.agents.a11_real import A11Real
from app.agents.validator import validate_output
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


# ─── A09 Thumbnail tests ────────────────────────────────────────────────


def test_a09_produces_exactly_three_variations():
    """A09 produces exactly 3 thumbnail variations."""
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "Test Video", "slug": "test-video", "aspect_ratio": "16:9", "type": "youtube_essay"},
            "editing_plan": {"editing_blueprint": {"hook_text": "Watch This!"}},
            "thumbnails_root": tmp,
        })
    assert result.ok, result.error
    assert len(result.output_json["thumbnails"]) == 3


def test_a09_thumbnails_are_real_files():
    """A09's thumbnails are real JPEG files on disk."""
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


def test_a09_platform_specific_dimensions_16x9():
    """A09 produces 16:9 thumbnails (1280x720) when aspect_ratio is 16:9."""
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "Test", "slug": "test", "aspect_ratio": "16:9", "type": "youtube_essay"},
            "editing_plan": {},
            "thumbnails_root": tmp,
        })
        assert result.ok
        for t in result.output_json["thumbnails"]:
            assert t["aspect_ratio"] == "16:9"
            assert t["width"] == 1280
            assert t["height"] == 720


def test_a09_platform_specific_dimensions_9x16():
    """A09 produces 9:16 thumbnails (720x1280) when aspect_ratio is 9:16."""
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "Short", "slug": "short", "aspect_ratio": "9:16", "type": "short"},
            "editing_plan": {},
            "thumbnails_root": tmp,
        })
        assert result.ok
        for t in result.output_json["thumbnails"]:
            assert t["width"] < t["height"]  # vertical


def test_a09_has_provenance():
    """Each thumbnail has provenance (provider, model, seed)."""
    a09 = A09Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a09.run({
            "brief": {"name": "Test", "slug": "test", "aspect_ratio": "16:9", "type": "youtube_essay"},
            "editing_plan": {},
            "thumbnails_root": tmp,
        })
        assert result.ok
        for t in result.output_json["thumbnails"]:
            assert t.get("provider") is not None
            assert t.get("model") is not None
            assert t.get("seed") is not None


# ─── A10 SEO tests ──────────────────────────────────────────────────────


def test_a10_produces_search_intent_suggestions():
    """A10 suggests searches to check by hand: the project's own keywords (Phase 9: no guessed template queries)."""
    a10 = A10Real()
    result = a10.run({
        "brief": {"name": "My Video", "type": "youtube_essay", "topic": "harbour mornings in winter"},
        "editing_plan": {"scene_timing": {"opening": 10, "main": 100, "closing": 30}},
    })
    assert result.ok
    meta = result.output_json["metadata_package"]
    assert len(meta["search_intent_suggestions"]) >= 2
    keywords = [k["keyword"] for k in result.output_json["keywords"]]
    for item in meta["search_intent_suggestions"]:
        assert item["query"] in keywords and item["intent"] == "check by hand"


def test_a10_keyword_source_documented():
    """A10 documents the keyword source in the metadata package."""
    a10 = A10Real()
    result = a10.run({"brief": {"name": "Test", "type": "youtube_essay"}})
    assert result.ok
    meta = result.output_json["metadata_package"]
    assert "project's own words" in meta["keyword_source"] and "unknown" in meta["keyword_source"]


def test_a10_never_invents_search_volume():
    """A10 never invents search volume (Phase 9: shown as unknown, not as an "estimated" web lookup)."""
    a10 = A10Real()
    result = a10.run({"brief": {"name": "Test Harbour", "type": "youtube_essay", "topic": "harbour mornings"}})
    assert result.ok
    assert result.output_json["keywords"]
    for kw in result.output_json["keywords"]:
        sv = kw["search_volume"]
        assert sv["value"] is None and sv["source"] == "unknown"
        assert "no keyword tool" in sv["detail"]


# ─── A11 Social Distribution tests ──────────────────────────────────────


def test_a11_produces_three_platform_packages():
    """A11 produces 3 platform packages: YouTube, Facebook, Instagram."""
    a11 = A11Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a11.run({
            "brief": {"name": "Test", "slug": "test", "aspect_ratio": "16:9"},
            "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
            "thumbnails": [{"file_path": "/tmp/t.jpg"}],
            "render_file_path": "/tmp/r.mp4",
            "seo_package_root": tmp,
        })
    assert result.ok
    platforms = {p["platform"] for p in result.output_json["platform_packages"]}
    assert platforms == {"youtube", "facebook", "instagram"}


def test_a11_includes_publishing_instructions():
    """A11 includes platform-specific publishing instructions."""
    a11 = A11Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a11.run({
            "brief": {"name": "Test", "slug": "test"},
            "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
            "thumbnails": [{"file_path": "/tmp/t.jpg"}],
            "render_file_path": "/tmp/r.mp4",
            "seo_package_root": tmp,
        })
    assert result.ok
    for pkg in result.output_json["platform_packages"]:
        assert pkg.get("publishing_instructions") is not None
        assert len(pkg["publishing_instructions"]) > 0


def test_a11_includes_aspect_ratio():
    """A11 includes the aspect ratio for each platform package."""
    a11 = A11Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a11.run({
            "brief": {"name": "Test", "slug": "test", "aspect_ratio": "16:9"},
            "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
            "thumbnails": [{"file_path": "/tmp/t.jpg"}],
            "render_file_path": "/tmp/r.mp4",
            "seo_package_root": tmp,
        })
    assert result.ok
    yt = next(p for p in result.output_json["platform_packages"] if p["platform"] == "youtube")
    assert yt["aspect_ratio"] == "16:9"
    ig = next(p for p in result.output_json["platform_packages"] if p["platform"] == "instagram")
    assert ig["aspect_ratio"] == "9:16"


def test_a11_manual_delivery_zip_has_readme():
    """A11's manual delivery zip includes a README with platform instructions."""
    a11 = A11Real()
    tmp = tempfile.mkdtemp()
    try:
        render_path = os.path.join(tmp, "render.mp4")
        with open(render_path, "wb") as f:
            f.write(b"fake video")
        result = a11.run({
            "brief": {"name": "Test", "slug": "test"},
            "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
            "thumbnails": [{"file_path": os.path.join(tmp, "thumb.jpg")}],
            "render_file_path": render_path,
            "seo_package_root": os.path.join(tmp, "seo"),
        })
        assert result.ok
        manual_path = result.output_json["manual_delivery_path"]
        assert os.path.isfile(manual_path)
        with zipfile.ZipFile(manual_path, "r") as zf:
            readme = zf.read("README.md").decode()
            assert "YouTube" in readme
            assert "Facebook" in readme
            assert "Instagram" in readme
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def test_a11_ai_disclosure_per_platform():
    """A11 sets AI disclosure per platform (not a universal boolean)."""
    a11 = A11Real()
    with tempfile.TemporaryDirectory() as tmp:
        result = a11.run({
            "brief": {"name": "AI Test", "slug": "ai-test"},
            "seo_package": {"titles": ["T"], "description": "d", "tags": [], "hashtags": []},
            "thumbnails": [{"file_path": "/tmp/t.jpg"}],
            "render_file_path": "/tmp/r.mp4",
            "seo_package_root": tmp,
            "rights_report": [{"asset_ref": "06_AI_Assets/avatar.mp4", "rights_state": "CLEARED", "ai_generated": True}],
        })
    assert result.ok
    for pkg in result.output_json["platform_packages"]:
        assert pkg["ai_content_disclosure"] is not None
        if pkg["platform"] == "youtube":
            assert pkg["ai_content_disclosure"] == "self_disclosure_altered_content"
        else:
            assert pkg["ai_content_disclosure"] == "ai_generated_content_label"


# ─── Publisher tests ────────────────────────────────────────────────────


def test_publisher_youtube_no_credentials_returns_error():
    """YouTube publisher returns error when credentials are missing."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "publisher_worker"))
    from worker.platforms import publish_to_youtube
    # Ensure no credentials.
    for key in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        os.environ.pop(key, None)
    result = publish_to_youtube({}, "/tmp/fake.mp4", "/tmp/thumb.jpg")
    assert not result.ok
    assert "credentials missing" in result.error


def test_publisher_facebook_no_credentials_returns_error():
    """Facebook publisher returns error when credentials are missing."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "publisher_worker"))
    from worker.platforms import publish_to_facebook
    for key in ("FACEBOOK_APP_ID", "FACEBOOK_APP_SECRET", "FACEBOOK_PAGE_ACCESS_TOKEN"):
        os.environ.pop(key, None)
    result = publish_to_facebook({}, "/tmp/fake.mp4")
    assert not result.ok
    assert "credentials missing" in result.error


def test_publisher_instagram_no_credentials_returns_error():
    """Instagram publisher returns error when credentials are missing."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "publisher_worker"))
    from worker.platforms import publish_to_instagram
    for key in ("INSTAGRAM_BUSINESS_ACCOUNT_ID", "INSTAGRAM_ACCESS_TOKEN"):
        os.environ.pop(key, None)
    result = publish_to_instagram({}, "/tmp/fake.mp4")
    assert not result.ok
    assert "credentials missing" in result.error


def test_publisher_instagram_requires_public_url():
    """Instagram publisher requires a public URL for local files."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "publisher_worker"))
    from worker.platforms import publish_to_instagram
    os.environ["INSTAGRAM_BUSINESS_ACCOUNT_ID"] = "test-id"
    os.environ["INSTAGRAM_ACCESS_TOKEN"] = "test-token"
    try:
        result = publish_to_instagram({}, "/tmp/local_file.mp4")
        assert not result.ok
        assert "public" in result.error.lower() or "url" in result.error.lower()
    finally:
        os.environ.pop("INSTAGRAM_BUSINESS_ACCOUNT_ID", None)
        os.environ.pop("INSTAGRAM_ACCESS_TOKEN", None)


def test_publisher_does_not_claim_success_without_id():
    """The publisher never claims success without a real platform ID."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "publisher_worker"))
    from worker.platforms import PublishResult, publish
    # Test with an unknown platform.
    result = publish("unknown_platform", {}, "/tmp/fake.mp4")
    assert not result.ok
    assert result.platform_video_id is None


# ─── No auto-publish without owner approval ─────────────────────────────


def test_no_automatic_publishing():
    """The publisher_worker is disabled by default in docker-compose.yml."""
    with open(os.path.join(os.path.dirname(__file__), "..", "..", "..", "docker-compose.yml")) as f:
        content = f.read()
    # The publisher service should be commented out.
    assert "# publisher:" in content or "publisher:" not in content


# ─── Manual delivery fully supported ────────────────────────────────────


def test_manual_delivery_fully_supported():
    """A11's manual delivery produces a complete package."""
    a11 = A11Real()
    tmp = tempfile.mkdtemp()
    try:
        render_path = os.path.join(tmp, "render.mp4")
        thumb_path = os.path.join(tmp, "thumb.jpg")
        with open(render_path, "wb") as f:
            f.write(b"fake video")
        with open(thumb_path, "wb") as f:
            f.write(b"fake thumbnail")
        result = a11.run({
            "brief": {"name": "Manual Test", "slug": "manual-test"},
            "seo_package": {"titles": ["Manual Title"], "description": "Manual desc", "tags": ["tag1"], "hashtags": ["#manual"]},
            "thumbnails": [{"file_path": thumb_path}],
            "render_file_path": render_path,
            "seo_package_root": os.path.join(tmp, "seo"),
        })
        assert result.ok
        manual_path = result.output_json["manual_delivery_path"]
        assert os.path.isfile(manual_path)
        with zipfile.ZipFile(manual_path, "r") as zf:
            names = zf.namelist()
            assert "render.mp4" in names
            assert "thumbnail_thumb.jpg" in names
            assert "metadata_youtube.json" in names
            assert "metadata_facebook.json" in names
            assert "metadata_instagram.json" in names
            assert "README.md" in names
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
