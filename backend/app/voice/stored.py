"""The transcripts in force for a project: the newest row per recording, unless it was taken back."""
from __future__ import annotations

from typing import Any, Dict

from sqlalchemy.orm import Session

from app.db.models import Transcript


def in_force(db: Session, project_id: str) -> Dict[str, Dict[str, Any]]:
    newest: Dict[str, Transcript] = {}
    rows = db.query(Transcript).filter(Transcript.project_id == project_id).order_by(Transcript.created_at, Transcript.id)
    for row in rows:
        newest[row.sha256] = row
    return {
        sha: {"format": row.format, "content": row.content, "changed_by": row.changed_by,
              "changed_at": row.created_at.isoformat()}
        for sha, row in newest.items() if not row.cleared
    }
