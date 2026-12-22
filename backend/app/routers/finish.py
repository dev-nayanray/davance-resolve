"""Finish: the sound, narration, subtitles, graphics and thumbnails of the cuts (Agents 7, 8 and 9).

You can listen to each cut's mix, read and download the subtitles, correct what is said in a
recording (the transcript), and set the choices the next run uses: music mood, narration voice,
subtitle languages, which cuts get burned-in subtitles, people for name captions, places, and the
pronunciation list. Nothing here reruns a step: the owner restarts the audio (or Fusion) step, as
for every other step. A paid AI voice cannot be chosen here; it needs the owner's approval first.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, Event, Project, Task, Transcript
from app.media.preview import allowed, sign
from app.routers.shots import latest_analysis
from app.sound.library import MOODS
from app.voice.stored import in_force
from app.voice.transcripts import parse_timed
from app.workflow.stages import WorkflowStage

router = APIRouter(prefix="/projects/{project_id}/finish", tags=["finish"])

SETTING_KEYS = ("music_mood", "music_track", "voice_provider", "narration_script", "narration_times", "subtitle_languages",
                "burn_subtitles", "people", "locations", "pronunciations", "credits", "sfx_at_sections", "thumbnail_text",
                "title")


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    return project


def _latest(db: Session, project_id: str, stage: WorkflowStage) -> Optional[AgentOutput]:
    task = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(stage), Task.output_id.isnot(None))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )
    return db.get(AgentOutput, task.output_id) if task else None


def _link(path: Optional[str], project: Project) -> Optional[str]:
    return sign(path) if allowed(path, project) else None


def _recordings(db: Session, project_id: str) -> List[Dict[str, Any]]:
    analysis = latest_analysis(db, project_id)
    given = in_force(db, project_id)
    rows = []
    for item in (analysis.output_json or {}).get("media_inventory", []) if analysis else []:
        if not (item.get("audio_tracks") or {}).get("value") or item.get("duplicate_of"):
            continue
        sha = item.get("sha256")
        rows.append({"sha256": sha, "file_name": os.path.basename(str(item.get("file_path") or "")),
                     "transcript": given.get(sha)})
    return rows


@router.get("")
def get_finish(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> Dict[str, Any]:
    project = _project(db, project_id)
    audio = (_latest(db, project_id, WorkflowStage.AUDIO) or AgentOutput()).output_json or {}
    fusion = (_latest(db, project_id, WorkflowStage.FUSION) or AgentOutput()).output_json or {}
    thumbs = (_latest(db, project_id, WorkflowStage.THUMBNAIL) or AgentOutput()).output_json or {}

    mixes = {}
    for kind, mix in (audio.get("mixes") or {}).items():
        mixes[kind] = {k: v for k, v in mix.items() if k not in {"stems", "mix_path", "voice"}} | {
            "url": _link(mix.get("mix_path"), project),
            "stems": {name: _link(path, project) for name, path in (mix.get("stems") or {}).items()},
            "voice_lufs": (mix.get("voice") or {}).get("lufs"),
        }
    subtitles = {}
    for kind, entry in (audio.get("subtitles") or {}).items():
        subtitles[kind] = {
            "cues": entry.get("cues") or [], "problems": entry.get("problems") or [],
            "timing": {k: v for k, v in (entry.get("timing") or {}).items() if k != "rows"},
            "timing_rows": (entry.get("timing") or {}).get("rows") or [],
            "languages": {lang: {k: v for k, v in data.items() if k not in {"srt", "vtt"}}
                          for lang, data in (entry.get("languages") or {}).items()},
            "burned": bool(entry.get("burn_cards")),
        }
    graphics = {
        kind: [{k: v for k, v in g.items() if k != "png"} | {"url": _link(g.get("png"), project)} for g in items]
        for kind, items in (fusion.get("graphics") or {}).items()
    }
    brief = project.brief or {}
    return {
        "has_audio_run": bool(audio), "has_graphics_run": bool(fusion),
        "clips": [{"file": os.path.basename(str(p.get("source_path") or "")), "measured_lufs": p.get("measured_lufs"),
                   "target_lufs": p.get("target_lufs"), "noise_reduction": p.get("noise_reduction")}
                  for p in (audio.get("audio_editing_plan") or {}).get("processed_audio_files") or []],
        "mixes": mixes,
        "narration": audio.get("narration") or {},
        "sound_library": audio.get("sound_library") or {},
        "subtitles": subtitles,
        "transcripts": audio.get("transcripts") or [],
        "pronunciation_review": audio.get("pronunciation_review") or {},
        "graphics": graphics,
        "graphics_notes": fusion.get("graphics_notes") or [],
        "graphics_checks": fusion.get("graphics_checks") or {},
        "manual_steps": fusion.get("manual_steps") or [],
        "thumbnails": [{k: v for k, v in t.items() if k != "file_path"} | {"url": _link(t.get("file_path"), project)}
                       for t in thumbs.get("thumbnails") or []],
        "thumbnail_review": thumbs.get("review_report") or {},
        "audio_warnings": audio.get("warnings") or [],
        "audio_notes": audio.get("notes") or [],
        "recordings": _recordings(db, project_id),
        "settings": {key: brief.get(key) for key in SETTING_KEYS},
        "choices": {"music_mood": sorted(MOODS), "voice_provider": ["own_recording", "system_draft", "none"],
                    "burn_subtitles": ["main", "highlight", "short"]},
    }


class Person(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    role: str = Field(default="", max_length=80)
    match: str = Field(min_length=1, max_length=80, description="a word from the clip's file or camera name")


class Place(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lon: Optional[float] = Field(default=None, ge=-180, le=180)
    section: Optional[str] = Field(default=None, max_length=64)


class Word(BaseModel):
    word: str = Field(min_length=1, max_length=80)
    say: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=200)


class SettingsIn(BaseModel):
    music_mood: Optional[Literal["calm", "uplifting", "energetic", "dramatic"]] = None
    music_track: Optional[str] = Field(default=None, max_length=200, description="a cleared music file name, or 'none'")
    voice_provider: Optional[Literal["own_recording", "system_draft", "none"]] = None
    narration_script: Optional[str] = Field(default=None, max_length=20000)
    narration_times: Optional[Dict[str, float]] = None
    subtitle_languages: Optional[List[str]] = Field(default=None, max_length=6)
    burn_subtitles: Optional[List[Literal["main", "highlight", "short"]]] = None
    people: Optional[List[Person]] = Field(default=None, max_length=30)
    locations: Optional[List[Place]] = Field(default=None, max_length=30)
    pronunciations: Optional[List[Word]] = Field(default=None, max_length=100)
    credits: Optional[List[str]] = Field(default=None, max_length=40)
    sfx_at_sections: Optional[bool] = None
    thumbnail_text: Optional[str] = Field(default=None, max_length=60)
    title: Optional[str] = Field(default=None, max_length=120)


@router.put("/settings")
def set_settings(project_id: str, body: SettingsIn, user: CurrentUser = Depends(require_editor),
                 db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Choices the next audio, Fusion and thumbnail runs use. Only the fields sent are changed."""
    project = _project(db, project_id)
    sent = body.model_dump(mode="json", exclude_unset=True)
    for code in sent.get("subtitle_languages") or []:
        if not (2 <= len(code) <= 8 and code.replace("-", "").isalpha()):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{code!r} is not a language code like ja or en")
    for name, seconds in (sent.get("narration_times") or {}).items():
        if seconds < 0 or os.path.basename(name) != name:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"narration time for {name!r} must be a file name and >= 0")
    if not sent:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "nothing to change")
    brief = dict(project.brief or {})
    brief.update(sent)
    project.brief = brief
    db.add(Event(project_id=project_id, event_type="finish_settings_changed", to_state="CHANGED", by=user.email,
                 reason="changed: " + ", ".join(sorted(sent))))
    db.commit()
    return {"settings": {key: brief.get(key) for key in SETTING_KEYS},
            "applies": "the next time the audio, Fusion or thumbnail step runs (owner: restart that step)"}


class TranscriptIn(BaseModel):
    format: Literal["srt", "vtt", "text"]
    content: str = Field(min_length=1, max_length=500_000)


@router.put("/transcripts/{sha256}")
def set_transcript(project_id: str, sha256: str, body: TranscriptIn, user: CurrentUser = Depends(require_editor),
                   db: Session = Depends(get_db)) -> Dict[str, Any]:
    _project(db, project_id)
    recording = next((r for r in _recordings(db, project_id) if r["sha256"] == sha256), None)
    if recording is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no recording with sound has this fingerprint in the latest analysis")
    if body.format in {"srt", "vtt"}:
        try:
            cues = len(parse_timed(body.content))
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"not a valid {body.format.upper()}: {exc}") from exc
    else:
        cues = None
        if not body.content.strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the text is empty")
    db.add(Transcript(project_id=project_id, sha256=sha256, format=body.format, content=body.content, cleared=False,
                      changed_by=user.id))
    db.add(Event(project_id=project_id, event_type="transcript_changed", to_state=body.format.upper(), by=user.email,
                 reason=f"{recording['file_name']}: {cues} cues" if cues is not None else f"{recording['file_name']}: text"))
    db.commit()
    return {"sha256": sha256, "transcript": in_force(db, project_id).get(sha256),
            "applies": "the next time the audio step runs (owner: restart the audio step)"}


@router.delete("/transcripts/{sha256}")
def clear_transcript(project_id: str, sha256: str, user: CurrentUser = Depends(require_editor),
                     db: Session = Depends(get_db)) -> Dict[str, Any]:
    _project(db, project_id)
    if sha256 not in in_force(db, project_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no transcript in force for this recording")
    db.add(Transcript(project_id=project_id, sha256=sha256, format="text", content="", cleared=True, changed_by=user.id))
    db.add(Event(project_id=project_id, event_type="transcript_changed", to_state="CLEARED", by=user.email,
                 reason=f"{sha256[:12]}: transcript taken back"))
    db.commit()
    return {"sha256": sha256, "transcript": None}


@router.get("/subtitles/{kind}", response_class=PlainTextResponse)
def download_subtitles(project_id: str, kind: Literal["main", "highlight", "short"],
                       language: str = Query(default="original", max_length=8),
                       fmt: Literal["srt", "vtt"] = Query(default="srt", alias="format"),
                       user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> PlainTextResponse:
    project = _project(db, project_id)
    audio = (_latest(db, project_id, WorkflowStage.AUDIO) or AgentOutput()).output_json or {}
    entry = (audio.get("subtitles") or {}).get(kind) or {}
    files = (entry.get("files") or {}).get("original") if language == "original" else (entry.get("languages") or {}).get(language)
    path = (files or {}).get(fmt)
    if not path or not project.root_path or not os.path.isfile(path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no {fmt.upper()} for the {kind} cut in {language!r}")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    name = f"{project.slug}_{kind}{'' if language == 'original' else '.' + language}.{fmt}"
    media = "text/vtt" if fmt == "vtt" else "application/x-subrip"
    return PlainTextResponse(text, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})
