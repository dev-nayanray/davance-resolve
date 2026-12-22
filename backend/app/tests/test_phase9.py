"""Phase 9: Agents 10-12. The publishing package from the project, the audience report, review and revision, and
nothing leaving the system without the owner's approval."""
from __future__ import annotations

import hashlib
import shutil

import pytest

from app.db.models import AgentOutput, ApprovalDecision, Project, ProjectAsset, Publication, Render, Task
from app.media import engine as media_engine
from app.publishing.chapters import build_chapters, timecode
from app.publishing.compare import compare_packages
from app.publishing.growth import audience_report
from app.publishing.keywords import apply_keyword_changes, find_keywords
from app.publishing.package import build_package
from app.tests._fixtures import ensure_fixtures
from app.workflow import machine
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus
from scripts.worker_loop import run_worker_once

CLIP_A, _, _ = ensure_fixtures()


# ─── Building blocks ────────────────────────────────────────────────────────


def _plan(sections, v1=None, v2=None, clips=None, short=None):
    edit = {"sections": [{"id": i, "title": t, "seconds": s} for i, t, s in sections],
            "main": {"tracks": {"V1": v1 or [], "V2": v2 or []}}, "clips": clips or []}
    if short:
        edit["short"] = short
    return {"editing_blueprint": {"edit": edit}}


SECTIONS = [("hook", "Hook", 4.5), ("location", "The place", 30.0), ("nature", "Nature and wildlife", 40.0),
            ("closing", "Closing", 12.0)]
CUES = [
    {"start": 4.6, "end": 7.5, "text": "We come down to the bay every morning before the boats go out."},
    {"start": 10.5, "end": 12.4, "text": "The tide decides what we will see today."},
    {"start": 35.0, "end": 38.0, "text": "Oyster rafts float on the calm water of the bay."},
    {"start": 40.0, "end": 44.0, "text": "In winter the oyster rafts are busy every morning."},
    {"start": 76.0, "end": 79.0, "text": "The boats come home before noon."},
]
PLACES = [{"name": "Matsushima Bay", "lat": 38.3687, "lon": 141.0646, "section": "location"}]


def test_chapters_start_at_zero_follow_the_edit_and_meet_youtube_rules():
    result = build_chapters(_plan(SECTIONS), 86.5, PLACES, CUES, {})
    chapters = result["chapters"]
    # The 4.5 s hook is too short for a chapter, so it joins "The place", which then starts at 0:00.
    assert [c["start_seconds"] for c in chapters] == [0.0, 34.5, 74.5]
    assert [c["end_seconds"] for c in chapters] == [34.5, 74.5, 86.5]
    assert chapters[0]["sections"] == ["hook", "location"]
    assert chapters[0]["title"] == "The place: Matsushima Bay"  # the place you tied to the section
    assert chapters[2]["title"] == "The boats come home before noon"  # a plain "Closing" gets the words said there
    assert result["youtube"] == {"ready": True, "reasons": []}
    assert any("joins 'The place'" in n for n in result["notes"])
    assert [c["timecode"] for c in chapters] == ["0:00", "0:34", "1:14"]


def test_a_short_cut_gets_no_chapters_and_says_why():
    result = build_chapters(_plan([("hook", "Hook", 4.5), ("main", "Main part", 33.8), ("closing", "Closing", 6.8)]),
                            45.1, [], [], {})
    assert result["youtube"]["ready"] is False
    assert "YouTube needs 3" in result["youtube"]["reasons"][0]
    assert result["chapters"][0]["start_seconds"] == 0.0


def test_your_chapter_names_win():
    result = build_chapters(_plan(SECTIONS), 86.5, PLACES, CUES, {"nature": "Oysters in winter"})
    assert result["chapters"][1]["title"] == "Oysters in winter"
    assert result["chapters"][1]["title_source"] == "your name for this chapter"


def test_timecode():
    assert (timecode(0), timecode(74.5), timecode(3725)) == ("0:00", "1:14", "1:02:05")


def test_keywords_come_from_the_project_and_have_no_invented_volume():
    content = {"name": "Bay Morning", "spoken": [c["text"] for c in CUES], "places": ["Matsushima Bay"],
               "people": ["Aiko Sato"]}
    rows = find_keywords(content)
    words = [r["keyword"] for r in rows]
    assert words[:2] == ["Matsushima Bay", "Aiko Sato"]
    assert "oyster rafts" in words  # said twice
    text = " ".join([content["name"], *content["spoken"], *content["places"], *content["people"]]).lower()
    for row in rows:
        assert row["keyword"].lower() in text, row  # nothing that is not in the project
        assert row["search_volume"]["value"] is None and row["search_volume"]["source"] == "unknown"
        assert row["found_in"]
    assert "decides" not in words  # said once, found nowhere else: too weak
    changed = apply_keyword_changes(rows, add=["winter harbour"], remove=["oyster rafts"])
    assert "oyster rafts" not in [r["keyword"] for r in changed]
    assert changed[-1] == {**changed[-1], "keyword": "winter harbour", "found_in": ["you"]}


def _input(**brief):
    return {
        "brief": {"name": "Bay Morning", "type": "documentary", "people": [{"name": "Aiko Sato", "role": "Harbour guide"}],
                  "locations": PLACES, "credits": ["Music: Calm Water by A. Composer (CC BY 4.0)"], **brief},
        "editing_plan": _plan(SECTIONS),
        "audio_plan": {"subtitles": {"main": {"cues": CUES}}},
        "render_metadata": {"duration_seconds": 86.5},
    }


def test_the_package_is_built_from_the_project_not_templates():
    pkg = build_package(_input(), {})
    assert pkg["titles"] and all("Complete Guide" not in t and "Like a Pro" not in t for t in pkg["titles"])
    assert pkg["chosen_title"] == "Matsushima Bay: Oyster Rafts"
    assert {s["source"] for s in pkg["title_sources"]}  # every title says where it came from
    desc = pkg["description"]
    assert "Chapters:\n0:00 The place: Matsushima Bay\n0:34" in desc
    assert "With: Aiko Sato, Harbour guide" in desc and "Filmed at: Matsushima Bay (38.3687, 141.0646)" in desc
    assert "Music: Calm Water by A. Composer (CC BY 4.0)" in desc
    assert pkg["hashtags"][0] == "#MatsushimaBay" and "#AikoSato" not in pkg["hashtags"]
    assert pkg["limits"]["title"]["longest"] <= 100 and pkg["limits"]["tags"]["length"] <= 500
    assert len(desc) <= 5000
    # The free mock provider's text is kept apart, marked, and not used.
    ai = pkg["ai_suggestion"]
    assert ai["mock"] is True and ai["used"] is False and "not used" in ai["note"]
    assert not set(ai["titles"]) & set(pkg["titles"])


def test_revision_words_and_your_overrides_are_applied():
    pkg = build_package(_input(), {"require_words": ["winter"], "avoid_words": ["Bay Morning"],
                                   "add_keywords": ["harbour life"], "remove_keywords": ["Aiko Sato"]})
    assert pkg["titles"] and all("winter" in t.lower() for t in pkg["titles"])
    assert not any("bay morning" in t.lower() for t in pkg["titles"])
    keywords = [k["keyword"] for k in pkg["keywords"]]
    assert "harbour life" in keywords and "Aiko Sato" not in keywords
    pkg = build_package(_input(), {"title": "Winter on the oyster rafts", "tags": ["oysters", "Matsushima"],
                                   "description": "My own words.", "chapter_titles": {"closing": "Home again"}})
    assert pkg["chosen_title"] == "Winter on the oyster rafts" and pkg["titles"][0] == pkg["chosen_title"]
    assert pkg["tags"] == ["oysters", "Matsushima"]
    # Your description is kept, and the credits the sources require still follow it, last.
    assert pkg["description"] == "My own words.\n\nSources:\n- Music: Calm Water by A. Composer (CC BY 4.0)"
    assert pkg["chapters"][-1]["title"] == "Home again"
    assert set(pkg["changes_applied"]) == {"title", "tags", "description", "chapter_titles"}


def test_audience_report_is_estimates_with_timecodes():
    v1 = [
        {"start": 0.0, "seconds": 4.5, "role": "B-roll", "source_file_id": "b1", "file": "street.mp4"},
        {"start": 4.5, "seconds": 30.0, "role": "A-roll", "source_file_id": "a1", "file": "guide.mp4"},
        {"start": 34.5, "seconds": 12.0, "role": "B-roll", "source_file_id": "b2", "file": "harbour.mp4"},
    ]
    v2 = [{"start": 10.0, "seconds": 3.0, "role": "B-roll", "source_file_id": "b1", "file": "street.mp4"}]
    clips = [{"source_file_id": "a1", "score": 0.95}, {"source_file_id": "b1", "score": 0.7}, {"source_file_id": "b2", "score": 0.9}]
    report = audience_report(_plan(SECTIONS, v1, v2, clips, short={"seconds": 30}), CUES, ["oyster rafts", "bay"], 46.5)
    assert report["label"].startswith("Estimates")
    assert report["hook"]["first_words_at"] == 4.6
    assert report["hook"]["suggested_opening_line"]["line"] == "Oyster rafts float on the calm water of the bay."
    kinds = {(r["kind"], r["timecode"]) for r in report["retention_risks"]}
    assert ("talk without cutaway", "0:13") in kinds  # 13 s to 34.5 s, no cutaway
    assert ("long shot", "0:13") in kinds and ("no words", "0:12") in kinds
    assert [h["file"] for h in report["highlights"]] == ["guide.mp4", "harbour.mp4", "street.mp4"]
    for idea in report["shorts_ideas"]:
        assert 15 <= idea["seconds"] <= 60 and idea["text"].endswith((".", "!", "?"))
    items = report["retention_risks"] + report["highlights"] + report["shorts_ideas"] + report["hook"]["findings"]
    assert items and all(i["basis"] == "estimate" for i in items)
    assert report["content_performance"]["available"] is False and report["engagement"]["available"] is False


def test_compare_shows_what_changed():
    before = build_package(_input(), {})
    after = build_package(_input(), {"title": "Winter on the oyster rafts", "add_keywords": ["harbour life"]})
    diff = compare_packages(before, after)
    assert diff["title"] == {"before": before["chosen_title"], "after": "Winter on the oyster rafts", "changed": True}
    assert diff["keywords"]["added"] == ["harbour life"] and diff["total_changes"] >= 2
    assert compare_packages(before, before)["total_changes"] == 0


# ─── The whole review, through the API ──────────────────────────────────────


GATE_DECISIONS = {
    WorkflowStage.EDITING_PLAN_APPROVAL: "editing_plan",
    WorkflowStage.COLOR_APPROVAL: "color_grade",
    WorkflowStage.AUDIO_APPROVAL: "audio_mix",
    WorkflowStage.FINAL_RIGHTS_REVIEW: "final_rights_review",
    WorkflowStage.FINAL_RENDER_APPROVAL: "final_render",
}


def _project(db, tmp_path, owner_id):
    project = machine.create_project(
        db, name="Bay Morning", slug="phase9-review", project_type="documentary", owner_id=owner_id,
        brief={"topic": "a harbour morning", "people": [{"name": "Aiko Sato", "role": "Harbour guide"}],
               "locations": [{"name": "Matsushima Bay", "lat": 38.3687, "lon": 141.0646}]},
        target_platforms={"youtube": True, "facebook": True, "instagram": True}, target_duration=5,
        aspect_ratio="16:9", frame_rate=30.0, resolution="640x360",
    )
    root = tmp_path / "phase9"
    media_engine.init_project_folders(str(root))
    clip = root / "02_Raw_Footage" / "clip_a.mp4"
    shutil.copy(CLIP_A, clip)
    evidence = root / "12_License_Evidence" / "license.txt"
    evidence.write_text("License evidence: owner-owned")
    project.root_path = str(root)
    project.folder_paths = {f: str(root / f) for f in media_engine.PROJECT_FOLDERS}
    db.add(ProjectAsset(project_id=project.id, folder="02_Raw_Footage", file_path=str(clip),
                        sha256=hashlib.sha256(clip.read_bytes()).hexdigest(), size=clip.stat().st_size, mime="video/mp4",
                        rights_state="PENDING", evidence_pointer=str(evidence),
                        metadata_json={"license_type": "owner-owned", "commercial_use": True}))
    db.commit()
    machine.advance(db, project.id)
    return project


def _latest(db, project_id, stage):
    db.expire_all()
    return (db.query(Task).filter(Task.project_id == project_id, Task.stage == int(stage))
            .order_by(Task.created_at.desc(), Task.id.desc()).first())


def _drive(db, project_id, owner_id, stop_at):
    """Run the workers and give test approvals (test database only) until `stop_at` waits for a decision."""
    for _ in range(80):
        if run_worker_once(db, worker_id="phase9"):
            continue
        db.expire_all()
        waiting = [t for t in db.query(Task).filter(Task.project_id == project_id) if machine.is_awaiting_decision(db, t)]
        if not waiting:
            raise AssertionError("nothing runs and nothing waits")
        gate = WorkflowStage(waiting[0].stage)
        if gate == stop_at:
            return waiting[0]
        output = machine.gate_artifact(db, waiting[0])
        machine.record_approval(db, project_id=project_id, approval_type=GATE_DECISIONS[gate],
                                artifact_ref=f"agent_outputs:{output.id}", artifact_version=machine.output_version(output),
                                decision=ApprovalDecision.APPROVE, decided_by=owner_id)
        machine.advance(db, project_id)
    raise AssertionError(f"{stop_at.name} never came")


def _run_all(db):
    while run_worker_once(db, worker_id="phase9"):
        pass


@pytest.mark.integration
def test_review_revision_compare_reject_approve_and_nothing_leaves_before_approval(
        db, tmp_path, client, owner_token, editor_token, viewer_token):
    token, owner_id = owner_token
    owner, editor, viewer = ({"Authorization": f"Bearer {t}"} for t in (token, editor_token[0], viewer_token[0]))
    service = {"X-Service-Token": "test-service-token"}
    project = _project(db, tmp_path, owner_id)
    pid = project.id
    base = f"/projects/{pid}"

    # Before the final render approval only the owner may download the render.
    _drive(db, pid, owner_id, WorkflowStage.FINAL_RENDER_APPROVAL)
    from app.render.dispatcher import main_renders

    render = main_renders(db.query(Render).filter(Render.project_id == pid)).one()
    assert client.get(f"{base}/renders/{render.id}/download", headers=viewer).status_code == 409
    assert client.get(f"{base}/renders/{render.id}/download", headers=editor).status_code == 409
    assert client.get(f"{base}/renders/{render.id}/download", headers=owner).status_code == 200

    _drive(db, pid, owner_id, WorkflowStage.PACKAGE_APPROVAL)
    assert client.get(f"{base}/renders/{render.id}/download", headers=viewer).status_code == 200

    # The package and the audience report are made.
    review = client.get(f"{base}/review", headers=viewer).json()
    package = review["package"]
    assert package["chosen_title"] and package["description"] and package["keywords"]
    assert "Matsushima Bay" in [k["keyword"] for k in package["keywords"]]
    assert all(k["search_volume"]["value"] is None for k in package["keywords"])
    assert package["audience_report"]["label"].startswith("Estimates")
    assert package["ai_suggestion"]["mock"] is True and package["ai_suggestion"]["titles"][0] not in package["titles"]
    assert review["gates"]["package"]["waiting"] is True and review["you"]["can_decide"] is False
    first_version = review["versions"][0]["task_id"]

    # Nothing leaves before approval: no zip, no "delivered", nothing for the publisher, no publish step.
    for headers in (viewer, owner):
        assert client.get(f"{base}/publishing/manual_delivery/download", headers=headers).status_code == 409
    assert client.post(f"{base}/publishing/manual_delivery", json={"platform": "youtube"}, headers=owner).status_code == 409
    assert client.get(f"{base}/publishing/pending", headers=service).json()["tasks"] == []
    with pytest.raises(ValueError):  # the publish gate is not open before the package is approved
        machine.record_approval(db, project_id=pid, approval_type="publish",
                                artifact_ref=review["gates"]["package"]["artifact_ref"],
                                artifact_version=review["gates"]["package"]["artifact_version"],
                                decision=ApprovalDecision.APPROVE, decided_by=owner_id)
    db.rollback()
    assert review["delivery"]["download"]["allowed"] is False
    assert _latest(db, pid, WorkflowStage.PUBLISHING_OR_MANUAL) is None

    # Your change (manual override) and a revision request.
    assert client.put(f"{base}/review/changes", json={"title": "Morning on Matsushima Bay"}, headers=viewer).status_code == 403
    assert client.put(f"{base}/review/changes", json={"title": "Morning on Matsushima Bay"}, headers=editor).status_code == 200
    revision = {"comment": "Use the place name and add oysters", "add_keywords": ["oyster rafts"],
                "require_words": ["Matsushima"]}
    assert client.post(f"{base}/review/revision", json=revision, headers=editor).status_code == 403
    response = client.post(f"{base}/review/revision", json=revision, headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["requested_on"] == "package"
    assert _latest(db, pid, WorkflowStage.SEO).status in (TaskStatus.PENDING, TaskStatus.QUEUED)
    _run_all(db)

    review = client.get(f"{base}/review", headers=owner).json()
    package = review["package"]
    assert package["chosen_title"] == "Morning on Matsushima Bay"
    assert all("matsushima" in t.lower() for t in package["titles"])
    assert "oyster rafts" in [k["keyword"] for k in package["keywords"]]
    assert set(package["changes_applied"]) >= {"title", "require_words", "add_keywords"}
    assert review["gates"]["package"]["waiting"] is True
    assert review["platform_packages"][0]["title"] == "Morning on Matsushima Bay"
    second_version = review["versions"][0]["task_id"]
    assert second_version != first_version

    # Compare the two versions.
    diff = client.get(f"{base}/review/compare", params={"a": second_version, "b": first_version}, headers=viewer).json()
    assert diff["before"]["task_id"] == first_version
    assert diff["title"]["changed"] and diff["title"]["after"] == "Morning on Matsushima Bay"
    assert "oyster rafts" in diff["keywords"]["added"]

    # Reject: a reason is needed, and the package stays locked.
    assert client.post(f"{base}/review/decision", json={"gate": "package", "decision": "REJECT"}, headers=owner).status_code == 422
    assert client.post(f"{base}/review/decision", json={"gate": "package", "decision": "REJECT", "comment": "not yet"},
                       headers=editor).status_code == 403
    assert client.post(f"{base}/review/decision", json={"gate": "package", "decision": "REJECT", "comment": "not yet"},
                       headers=owner).status_code == 200
    assert client.get(f"{base}/publishing/manual_delivery/download", headers=owner).status_code == 409

    # A new version (the owner restarts the SEO step); your title is still there. Then approve.
    assert client.post(f"{base}/restart", json={"stage": int(WorkflowStage.SEO), "reason": "after the rejection"},
                       headers=owner).status_code == 200
    _run_all(db)
    review = client.get(f"{base}/review", headers=owner).json()
    assert review["package"]["chosen_title"] == "Morning on Matsushima Bay"
    assert len([v for v in review["versions"] if v["has_output"]]) >= 3
    assert client.post(f"{base}/review/decision", json={"gate": "package", "decision": "APPROVE"},
                       headers=owner).status_code == 200

    # Approved package: the zip downloads, but delivery still needs the publish approval.
    assert client.get(f"{base}/publishing/manual_delivery/download", headers=viewer).status_code == 200
    assert client.post(f"{base}/publishing/manual_delivery", json={"platform": "youtube"}, headers=owner).status_code == 409
    assert client.get(f"{base}/publishing/pending", headers=service).json()["tasks"] == []
    assert client.post(f"{base}/review/decision", json={"gate": "publish", "decision": "APPROVE"},
                       headers=owner).status_code == 200
    _run_all(db)
    assert client.post(f"{base}/publishing/manual_delivery", json={"platform": "youtube"}, headers=owner).status_code == 200
    pending = client.get(f"{base}/publishing/pending", headers=service).json()["tasks"]
    assert {t["platform"] for t in pending} == {"youtube", "facebook", "instagram"}
    assert all(t["package"]["title"] == "Morning on Matsushima Bay" for t in pending)
    assert db.query(Publication).filter(Publication.project_id == pid).count() == 4


def test_a_change_request_can_only_redo_a_step_the_package_is_built_from(db, tmp_path, owner_token):
    _, owner_id = owner_token
    project = _project(db, tmp_path, owner_id)
    gate = _drive(db, project.id, owner_id, WorkflowStage.PACKAGE_APPROVAL)
    output = machine.gate_artifact(db, gate)
    common = dict(project_id=project.id, approval_type="package", artifact_ref=f"agent_outputs:{output.id}",
                  artifact_version=machine.output_version(output), decided_by=owner_id)
    with pytest.raises(ValueError, match="not a step"):
        machine.record_approval(db, decision=ApprovalDecision.REQUEST_CHANGES, comments="x",
                                redo_stage=WorkflowStage.FINAL_DELIVERY, **common)
    with pytest.raises(ValueError, match="only be given with a change request"):
        machine.record_approval(db, decision=ApprovalDecision.APPROVE, redo_stage=WorkflowStage.SEO, **common)
    db.rollback()
    # Clearing your title brings back the agent's own.
    from app.publishing import changes

    changes.record(db, project.id, "title", "Mine", by=owner_id)
    changes.record(db, project.id, "title", "", by=owner_id)
    db.commit()
    assert "title" not in changes.in_force(db, project.id)
    assert db.get(Project, project.id) is not None and db.get(AgentOutput, output.id) is not None


def test_agent_10_names_your_changes_in_plain_words_and_adds_the_audience_report():
    from app.agents.a10_real import A10Real

    result = A10Real().run({**_input(), "package_changes": {"title": "Winter on the oyster rafts", "add_keywords": ["harbour life"]}})
    assert result.ok, result.error
    out = result.output_json
    assert "Your changes applied: keywords to add, your title." in out["summary"]
    assert out["chosen_title"] == "Winter on the oyster rafts"
    assert out["audience_report"]["label"].startswith("Estimates")
    assert out["chapter_check"]["ready"] is True and out["chapters"][0]["start_seconds"] == 0.0
