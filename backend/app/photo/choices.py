"""Your choices for the photos, kept until you clear them, and applied by the photo agents on every run.

A choice is for one photo (its original's SHA-256) or for all of them ("*"); a photo's own choice wins over "*".
The newest row for a (photo, field) is in force; a cleared row takes it back.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.db.models import PhotoChoice
from app.photo.recipe import LOOKS

ALL = "*"
FORMATS: Dict[str, Dict[str, Any]] = {
    "instagram_square": {"label": "Instagram square", "size": [1080, 1080]},
    "instagram_portrait": {"label": "Instagram portrait", "size": [1080, 1350]},
    "story": {"label": "Story / Reel cover", "size": [1080, 1920]},
    "facebook_link": {"label": "Facebook link image", "size": [1200, 630]},
    "youtube_thumbnail": {"label": "YouTube thumbnail", "size": [1280, 720]},
    "poster_a4": {"label": "A4 poster, 300 ppi", "size": [2480, 3508]},
    "product_white": {"label": "Product on white, square", "size": [2000, 2000]},
}
EXPORT_FORMATS = ("jpeg", "png", "tiff")

FIELDS: Dict[str, str] = {
    "keep": "keep or leave out",
    "portrait": "a portrait (retouch it)",
    "look": "look",
    "color": "colour",
    "exposure": "exposure (stops)",
    "crop": "crop",
    "retouch": "retouching",
    "background": "background",
    "remove_objects": "areas to remove",
    "formats": "formats to design",
    "text": "text on the designs",
    "export": "export settings",
}
PROJECT_ONLY = {"formats", "text", "export"}


def _clean(field: str, value: Any) -> Any:
    """The value as stored, or ValueError with a reason a person can act on. None/"" means "take it back"."""
    if value in (None, "", []):
        return None
    if field == "keep":
        if value not in ("keep", "leave_out"):
            raise ValueError("keep must be 'keep' or 'leave_out'")
        return value
    if field == "portrait":
        return bool(value)
    if field == "look":
        if value not in LOOKS:
            raise ValueError(f"look must be one of {', '.join(LOOKS)}")
        return value
    if field == "color":
        if value not in ("as_shot", "balanced", "neutral"):
            raise ValueError("colour must be 'as_shot', 'balanced' or 'neutral'")
        return value
    if field == "exposure":
        stops = float(value)
        if not -3 <= stops <= 3:
            raise ValueError("exposure must be between -3 and +3 stops")
        return round(stops, 2)
    if field == "crop":
        if value != "none" and not re.fullmatch(r"\d{1,2}:\d{1,2}", str(value)):
            raise ValueError("crop must be a ratio such as 4:5, or 'none'")
        return str(value)
    if field == "retouch":
        if value not in ("off", "light", "natural"):
            raise ValueError("retouching must be 'off', 'light' or 'natural'")
        return value
    if field == "background":
        if value in ("remove", "white") or re.fullmatch(r"colour:#[0-9a-fA-F]{6}", str(value)) or \
                re.fullmatch(r"photo:[0-9a-f]{64}", str(value)):
            return value
        raise ValueError("background must be 'remove', 'white', 'colour:#rrggbb' or 'photo:<one of your photos>'")
    if field == "remove_objects":
        boxes = []
        for b in value:
            box = {k: float(b[k]) for k in ("x", "y", "w", "h")}
            if not (0 <= box["x"] < 1 and 0 <= box["y"] < 1 and 0 < box["w"] <= 1 and 0 < box["h"] <= 1):
                raise ValueError("an area is given as x, y, w, h in fractions of the photo (0 to 1)")
            boxes.append(box)
        return boxes
    if field == "formats":
        unknown = [f for f in value if f not in FORMATS]
        if unknown:
            raise ValueError(f"unknown format(s): {', '.join(unknown)}")
        return list(dict.fromkeys(value))
    if field == "text":
        text = str(value).strip()
        if len(text) > 120:
            raise ValueError("text on a design is limited to 120 characters")
        return text
    if field == "export":
        fmt = value.get("format", "jpeg")
        if fmt not in EXPORT_FORMATS:
            raise ValueError(f"export format must be one of {', '.join(EXPORT_FORMATS)}")
        depth = int(value.get("bit_depth", 8))
        if depth not in (8, 16) or (fmt == "jpeg" and depth != 8):
            raise ValueError("bit depth is 8, or 16 for PNG and TIFF")
        long_side = value.get("long_side")
        if long_side is not None and not 320 <= int(long_side) <= 12000:
            raise ValueError("the long side must be between 320 and 12000 pixels")
        quality = int(value.get("quality", 92))
        if not 50 <= quality <= 100:
            raise ValueError("JPEG quality must be between 50 and 100")
        return {"format": fmt, "bit_depth": depth, "long_side": int(long_side) if long_side else None,
                "quality": quality, "metadata": bool(value.get("metadata", True))}
    raise ValueError(f"unknown choice {field!r}")


def _newest(db: Session, project_id: str) -> Dict[tuple, PhotoChoice]:
    newest: Dict[tuple, PhotoChoice] = {}
    for row in (db.query(PhotoChoice).filter(PhotoChoice.project_id == project_id)
                .order_by(PhotoChoice.created_at, PhotoChoice.id)):
        newest[(row.photo, row.field)] = row
    return newest


def in_force(db: Session, project_id: str) -> Dict[str, Dict[str, Any]]:
    """{photo sha or "*": {field: value}}."""
    out: Dict[str, Dict[str, Any]] = {}
    for (photo, field), row in _newest(db, project_id).items():
        if not row.cleared:
            out.setdefault(photo, {})[field] = row.value
    return out


def for_photo(choices: Dict[str, Dict[str, Any]], sha: str) -> Dict[str, Any]:
    """The choices that apply to one photo: the project's, then the photo's own on top."""
    return {**(choices.get(ALL) or {}), **(choices.get(sha) or {})}


def listing(db: Session, project_id: str) -> List[Dict[str, Any]]:
    return [{"photo": photo, "field": field, "label": FIELDS.get(field, field), "value": row.value, "note": row.note,
             "changed_by": row.changed_by, "changed_at": row.created_at.isoformat()}
            for (photo, field), row in sorted(_newest(db, project_id).items(), key=lambda kv: kv[1].id) if not row.cleared]


def history(db: Session, project_id: str) -> List[Dict[str, Any]]:
    rows = (db.query(PhotoChoice).filter(PhotoChoice.project_id == project_id)
            .order_by(PhotoChoice.created_at.desc(), PhotoChoice.id.desc()).limit(200))
    return [{"photo": r.photo, "field": r.field, "value": r.value, "cleared": r.cleared, "note": r.note,
             "changed_by": r.changed_by, "changed_at": r.created_at.isoformat()} for r in rows]


def record(db: Session, project_id: str, photo: str, field: str, value: Any, *, by: Optional[int],
           note: Optional[str] = None) -> PhotoChoice:
    """Save one choice (an empty value takes it back). The caller commits."""
    if field not in FIELDS:
        raise ValueError(f"unknown choice {field!r}")
    if field in PROJECT_ONLY and photo != ALL:
        raise ValueError(f"{FIELDS[field]} is chosen for the whole project")
    if photo != ALL and not re.fullmatch(r"[0-9a-f]{64}", photo):
        raise ValueError("a photo is named by its original's SHA-256")
    cleaned = _clean(field, value)
    row = PhotoChoice(project_id=project_id, photo=photo, field=field, value=cleaned, cleared=cleaned is None,
                      note=note, changed_by=by)
    db.add(row)
    return row
