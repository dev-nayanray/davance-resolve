"""Your changes to the publishing package: manual overrides and revision words, kept until you clear them.

The newest row for a (field, key) is in force; a cleared row takes it back. Agent 10 applies what is in force on
every run, so a rerun never loses your work.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.db.models import PackageChange

TEXT_FIELDS = ("title", "description")
LIST_FIELDS = ("tags", "require_words", "avoid_words", "add_keywords", "remove_keywords")
FIELDS = TEXT_FIELDS + LIST_FIELDS + ("chapter_title",)
LABELS = {
    "title": "your title", "description": "your description", "tags": "your tags",
    "chapter_title": "your chapter name", "chapter_titles": "your chapter names", "require_words": "words every title must have",
    "avoid_words": "words to avoid", "add_keywords": "keywords to add", "remove_keywords": "keywords to leave out",
}


def _newest(db: Session, project_id: str) -> Dict[tuple, PackageChange]:
    newest: Dict[tuple, PackageChange] = {}
    rows = (db.query(PackageChange).filter(PackageChange.project_id == project_id)
            .order_by(PackageChange.created_at, PackageChange.id))
    for row in rows:
        newest[(row.field, row.key)] = row
    return newest


def in_force(db: Session, project_id: str) -> Dict[str, Any]:
    """{field: value}, with chapter names under "chapter_titles" as {section id: name}."""
    out: Dict[str, Any] = {}
    for (field, key), row in _newest(db, project_id).items():
        if row.cleared:
            continue
        if field == "chapter_title":
            out.setdefault("chapter_titles", {})[key] = row.value
        else:
            out[field] = row.value
    return out


def listing(db: Session, project_id: str) -> List[Dict[str, Any]]:
    """The changes in force, for the Review page."""
    return [
        {"field": field, "key": key or None, "label": LABELS.get(field, field), "value": row.value,
         "revision": row.revision, "note": row.note, "changed_by": row.changed_by, "changed_at": row.created_at.isoformat()}
        for (field, key), row in sorted(_newest(db, project_id).items(), key=lambda kv: kv[1].id)
        if not row.cleared
    ]


def history(db: Session, project_id: str) -> List[Dict[str, Any]]:
    rows = (db.query(PackageChange).filter(PackageChange.project_id == project_id)
            .order_by(PackageChange.created_at.desc(), PackageChange.id.desc()).limit(100))
    return [{"field": r.field, "key": r.key or None, "value": r.value, "cleared": r.cleared, "revision": r.revision,
             "note": r.note, "changed_by": r.changed_by, "changed_at": r.created_at.isoformat()} for r in rows]


def _clean(field: str, value: Any) -> Any:
    if field in LIST_FIELDS:
        items = [str(v).strip() for v in (value or []) if str(v).strip()]
        return list(dict.fromkeys(items))
    return str(value or "").strip()


def record(db: Session, project_id: str, field: str, value: Any, *, key: str = "", by: Optional[int],
           note: Optional[str] = None, revision: bool = False) -> PackageChange:
    """Save one change (empty value: takes the change back). The caller commits."""
    if field not in FIELDS:
        raise ValueError(f"unknown field {field!r}")
    if field == "chapter_title" and not key:
        raise ValueError("a chapter name needs the section it belongs to")
    cleaned = _clean(field, value)
    row = PackageChange(project_id=project_id, field=field, key=key, value=cleaned or None, cleared=not cleaned,
                        revision=revision, note=note, changed_by=by)
    db.add(row)
    return row
