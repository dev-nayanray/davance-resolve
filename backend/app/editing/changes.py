"""The edit changes in force for a project: the newest row per clip, unless it was taken back."""
from __future__ import annotations

from typing import Any, Dict

from sqlalchemy.orm import Session

from app.db.models import EditChange


def in_force(db: Session, project_id: str) -> Dict[str, Dict[str, Any]]:
    newest: Dict[str, EditChange] = {}
    rows = db.query(EditChange).filter(EditChange.project_id == project_id).order_by(EditChange.created_at, EditChange.id)
    for row in rows:
        newest[row.sha256] = row
    return {
        sha: {"role": row.role, "panel": row.panel, "in_seconds": row.in_seconds, "out_seconds": row.out_seconds,
              "note": row.note, "changed_by": row.changed_by, "changed_at": row.created_at.isoformat()}
        for sha, row in newest.items() if not row.cleared
    }
