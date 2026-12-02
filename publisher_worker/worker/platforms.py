"""Platform adapters — YouTube / Facebook / Instagram.

Phase 6: stubs that return `error: 'platform-API-not-configured'` until the
owner provides credentials. The adapter interface is fixed so the worker
can drop in real implementations when credentials are configured.

Each adapter:
  - Loads credentials from the environment (set by the worker at startup).
  - NEVER logs credentials (logging filters strip known secret patterns).
  - Uploads the video + metadata to the platform.
  - Returns a result with the platform video ID (on success) or an error.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class PublishResult:
    """The result of a platform publish attempt."""

    ok: bool
    platform_video_id: Optional[str] = None
    error: Optional[str] = None


def _has_credentials(platform: str) -> bool:
    """Return True if the platform's credentials are set in the environment."""
    if platform == "youtube":
        return all(os.environ.get(k) for k in (
            "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"
        ))
    if platform == "facebook":
        return all(os.environ.get(k) for k in (
            "FACEBOOK_APP_ID", "FACEBOOK_APP_SECRET", "FACEBOOK_PAGE_ACCESS_TOKEN"
        ))
    if platform == "instagram":
        return all(os.environ.get(k) for k in (
            "INSTAGRAM_BUSINESS_ACCOUNT_ID", "INSTAGRAM_ACCESS_TOKEN"
        ))
    return False


def publish_to_youtube(package: Dict[str, Any], video_file_path: str, thumbnail_path: Optional[str] = None) -> PublishResult:
    """Upload a video to YouTube via the Data API v3.

    Phase 6 stub: returns an error if credentials are not set. The real
    implementation (when the owner configures credentials) uses the Google
    API client to:
      1. Refresh the OAuth2 access token.
      2. Upload the video (resumable upload).
      3. Set the video metadata (title, description, tags, category, thumbnail).
      4. Return the YouTube video ID.
    """
    if not _has_credentials("youtube"):
        return PublishResult(ok=False, error="platform-API-not-configured: YouTube credentials missing")
    # Real implementation goes here when credentials are configured.
    return PublishResult(ok=False, error="YouTube publish not yet implemented (Phase 7+)")


def publish_to_facebook(package: Dict[str, Any], video_file_path: str) -> PublishResult:
    """Upload a video to Facebook via the Graph API.

    Phase 6 stub.
    """
    if not _has_credentials("facebook"):
        return PublishResult(ok=False, error="platform-API-not-configured: Facebook credentials missing")
    return PublishResult(ok=False, error="Facebook publish not yet implemented (Phase 7+)")


def publish_to_instagram(package: Dict[str, Any], video_file_path: str) -> PublishResult:
    """Upload a video to Instagram via the Graph API (business account).

    Phase 6 stub.
    """
    if not _has_credentials("instagram"):
        return PublishResult(ok=False, error="platform-API-not-configured: Instagram credentials missing")
    return PublishResult(ok=False, error="Instagram publish not yet implemented (Phase 7+)")


PUBLISHERS = {
    "youtube": publish_to_youtube,
    "facebook": publish_to_facebook,
    "instagram": publish_to_instagram,
}


def publish(platform: str, package: Dict[str, Any], video_file_path: str, thumbnail_path: Optional[str] = None) -> PublishResult:
    """Dispatch to the right platform publisher."""
    publisher = PUBLISHERS.get(platform)
    if publisher is None:
        return PublishResult(ok=False, error=f"unknown platform: {platform!r}")
    if platform == "youtube":
        return publisher(package, video_file_path, thumbnail_path)
    return publisher(package, video_file_path)
