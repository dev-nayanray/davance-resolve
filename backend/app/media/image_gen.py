"""Image generation helper — mock + real provider stub.

A09 (Thumbnail & Visual Design) uses this to produce thumbnail background
images. The mock provider uses Pillow to generate a real JPEG with the
project name + palette, so the dev/test path produces real image files (and
the dashboard can preview them). The real provider (Phase 6+ when the owner
configures IMAGE_API_PROVIDER) calls the configured image-generation API.

Hard rules:
  - Generated images go to 10_Thumbnails/ (NOT to original-media folders).
  - Every generated image is recorded in the agent output with provenance
    (provider, model, prompt, seed, file_path).
  - The agent framework records the cost in agent_outputs.
"""
from __future__ import annotations

import hashlib
import os
import random
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger


@dataclass
class GeneratedImage:
    """The result of an image-generation call."""

    file_path: str
    width: int
    height: int
    palette: List[str]
    text: str
    provider: str
    model: str
    seed: int
    prompt: str
    cost_usd: float
    error: Optional[str] = None


def _mock_generate(
    output_path: str,
    prompt: str,
    width: int = 1280,
    height: int = 720,
    palette: Optional[List[str]] = None,
    text: str = "",
    seed: Optional[int] = None,
) -> GeneratedImage:
    """Generate a thumbnail-like image with Pillow (mock provider).

    Produces a real JPEG with a gradient background (from the palette),
    the project name as overlay text, and a small "variation" badge. The
    image is real (Pillow writes actual pixels) so the dashboard can
    preview it and the source-of-truth validator can verify file existence.
    """
    from PIL import Image, ImageDraw, ImageFont

    if palette is None or len(palette) < 2:
        palette = ["#1e293b", "#3b82f6", "#ffffff"]
    if seed is None:
        seed = random.randint(0, 1_000_000)

    # Parse the palette hex colors to RGB tuples.
    def _hex(s: str) -> tuple[int, int, int]:
        s = s.lstrip("#")
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))

    c1 = _hex(palette[0])
    c2 = _hex(palette[1])
    text_color = _hex(palette[2]) if len(palette) > 2 else (255, 255, 255)

    # Build a vertical gradient background.
    img = Image.new("RGB", (width, height), c1)
    draw = ImageDraw.Draw(img)
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(c1[0] * (1 - t) + c2[0] * t)
        g = int(c1[1] * (1 - t) + c2[1] * t)
        b = int(c1[2] * (1 - t) + c2[2] * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Add a "noise" pattern seeded by `seed` for variation.
    rng = random.Random(seed)
    for _ in range(40):
        x = rng.randint(0, width - 1)
        y = rng.randint(0, height - 1)
        r = rng.randint(8, 60)
        col = (
            rng.randint(150, 255),
            rng.randint(150, 255),
            rng.randint(150, 255),
        )
        draw.ellipse([x - r, y - r, x + r, y + r], fill=col, outline=None)

    # Add the text overlay (project name) — large, bold, centered.
    if text:
        try:
            # Use the default Pillow font (no external font file).
            font = ImageFont.load_default(size=48)  # type: ignore[arg-type]
        except Exception:
            font = ImageFont.load_default()
        # Center the text.
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = (width - tw) // 2
        ty = (height - th) // 2
        # Shadow for readability.
        draw.text((tx + 3, ty + 3), text, fill=(0, 0, 0), font=font)
        draw.text((tx, ty), text, fill=text_color, font=font)

    # Add a small "AI-generated" badge in the corner.
    try:
        badge_font = ImageFont.load_default(size=14)  # type: ignore[arg-type]
    except Exception:
        badge_font = ImageFont.load_default()
    draw.text((10, 10), "AI-generated", fill=(255, 255, 255), font=badge_font)

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    img.save(output_path, "JPEG", quality=85)

    return GeneratedImage(
        file_path=output_path,
        width=width,
        height=height,
        palette=palette,
        text=text,
        provider="mock",
        model="mock-1",
        seed=seed,
        prompt=prompt,
        cost_usd=0.0,  # mock is free
    )


def generate_thumbnail(
    output_path: str,
    prompt: str,
    *,
    width: int = 1280,
    height: int = 720,
    palette: Optional[List[str]] = None,
    text: str = "",
    seed: Optional[int] = None,
    provider: str = "mock",
) -> GeneratedImage:
    """Generate a thumbnail image.

    Args:
      output_path: full path to the JPEG file (in 10_Thumbnails/).
      prompt: the text prompt (used by the real provider; ignored by mock).
      width, height: image dimensions (default 1280x720 for 16:9).
      palette: 3 hex colors [bg1, bg2, text].
      text: overlay text (project name / hook).
      seed: deterministic seed for the mock generator.
      provider: 'mock' (default) or the configured real provider.

    Returns a GeneratedImage. The mock provider always succeeds; the real
    provider may return an error in the `error` field (the agent framework
    treats an error as a retry-able failure).
    """
    if provider == "mock":
        return _mock_generate(output_path, prompt, width, height, palette, text, seed)
    # Real provider: call the configured IMAGE_API. Phase 6 stub returns an
    # error (the owner must configure IMAGE_API_PROVIDER + IMAGE_API_KEY).
    return GeneratedImage(
        file_path=output_path, width=width, height=height, palette=palette or [],
        text=text, provider=provider, model="unconfigured", seed=seed or 0,
        prompt=prompt, cost_usd=0.0, error=f"provider {provider!r} not configured",
    )


# ─── Aspect-ratio-aware thumbnail sizes ──────────────────────────────────


THUMBNAIL_SIZES = {
    "16:9": (1280, 720),    # YouTube standard
    "9:16": (720, 1280),    # Shorts / Reels
    "1:1": (1080, 1080),    # Instagram feed
    "4:5": (1080, 1350),    # Instagram portrait
}


def thumbnail_size_for_aspect(aspect: str) -> tuple[int, int]:
    """Return the (width, height) for the given aspect ratio."""
    return THUMBNAIL_SIZES.get(aspect, (1280, 720))
