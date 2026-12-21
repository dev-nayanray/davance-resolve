"""Phase 3: shared infrastructure. Manual-work lock, version compare, licence registry, library, LUTs, cameras, backup."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.models import ProjectAsset, RightsState, Task, User, UserRole
from app.tests.test_core_defects import _clip, _decide, _drain, _latest, _project_with_clips
from app.routers.library import licence_warnings
from app.workflow.compare import compare
from app.tests.test_owner_control import _auth
from app.workflow import machine
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus
from scripts.worker_loop import run_worker_once


@pytest.fixture
def project(db, tmp_path):
    clips = [_clip(tmp_path / "p" / "02_Raw_Footage" / f"clip{i}.mp4", seconds=4, source=s) for i, s in enumerate(("testsrc", "smptebars"))]
    return _project_with_clips(db, tmp_path / "p", clips)


def _second_editor(db):
    user = User(email="editor2@example.com", role=UserRole.EDITOR, hashed_password=hash_password("test1234"))
    db.add(user)
    db.commit()
    return create_access_token(user.id, user.email, user.role.value), user.id


def _first_queued(db, project_id):
    machine.advance(db, project_id)
    return db.query(Task).filter(Task.project_id == project_id, Task.status == TaskStatus.QUEUED).order_by(Task.stage).first()


# ─── manual-work lock ─────────────────────────────────────────────────────


def test_a_locked_step_does_not_run_until_it_is_released(client, db, project, owner_token):
    owner = _auth(owner_token)
    task = _first_queued(db, project.id)
    response = client.post(f"/tasks/{task.id}/lock", json={"note": "fixing the brief by hand"}, headers=owner)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PENDING" and body["hold_reason"] == machine.HOLD_LOCKED
    assert body["lock"]["user_id"] == owner_token[1] and body["lock"]["note"] == "fixing the brief by hand"
    assert run_worker_once(db, worker_id="w") is False  # nothing else is ready either
    detail = client.get(f"/projects/{project.id}", headers=owner).json()
    assert next(t for t in detail["tasks"] if t["id"] == task.id)["lock"]["name"] == "owner@example.com"
    assert client.delete(f"/tasks/{task.id}/lock", headers=owner).json()["status"] == "QUEUED"
    assert run_worker_once(db, worker_id="w") is True


def test_a_running_or_finished_step_cannot_be_locked(client, db, project, owner_token):
    owner = _auth(owner_token)
    running = machine.claim_next_task(db, worker_id="w")
    response = client.post(f"/tasks/{running.id}/lock", json={}, headers=owner)
    assert response.status_code == 409 and "stop it" in response.json()["detail"]
    machine.stop_task(db, running.id, by="1", reason="test")
    machine.retry_task(db, running.id, by="1")
    _drain(db)
    done = _latest(db, project.id, WorkflowStage.MEDIA_SCAN)
    assert client.post(f"/tasks/{done.id}/lock", json={}, headers=owner).status_code == 409
    gate = _latest(db, project.id, WorkflowStage.EDITING_PLAN_APPROVAL)
    assert "owner decision" in client.post(f"/tasks/{gate.id}/lock", json={}, headers=owner).json()["detail"]


def test_an_editor_locks_only_their_own_step_and_only_the_holder_or_owner_releases(
    client, db, project, owner_token, editor_token, viewer_token
):
    task = _first_queued(db, project.id)
    editor, viewer, owner = _auth(editor_token), _auth(viewer_token), _auth(owner_token)
    other = _auth(_second_editor(db))
    assert client.post(f"/tasks/{task.id}/lock", json={}, headers=editor).status_code == 403  # not assigned
    assert client.post(f"/tasks/{task.id}/lock", json={}, headers=viewer).status_code == 403
    machine.assign_task(db, task.id, editor_token[1], by="1")
    assert client.post(f"/tasks/{task.id}/lock", json={"note": "grading by hand"}, headers=editor).status_code == 200
    machine.assign_task(db, task.id, None, by="1")
    machine.assign_task(db, task.id, db.query(User).filter(User.email == "editor2@example.com").one().id, by="1")
    assert client.post(f"/tasks/{task.id}/lock", json={}, headers=other).status_code == 409  # someone else holds it
    assert client.delete(f"/tasks/{task.id}/lock", headers=other).status_code == 403
    assert client.delete(f"/tasks/{task.id}/lock", headers=owner).json()["lock"] is None


def test_locking_again_renews_and_an_expired_lock_lets_the_step_run(client, db, project, owner_token):
    owner = _auth(owner_token)
    task = _first_queued(db, project.id)
    first = client.post(f"/tasks/{task.id}/lock", json={"hours": 1}, headers=owner).json()["lock"]
    renewed = client.post(f"/tasks/{task.id}/lock", json={"hours": 2}, headers=owner).json()["lock"]
    assert renewed["since"] == first["since"] and renewed["expires_at"] > first["expires_at"]
    db.expire_all()
    held = db.get(Task, task.id)
    held.lock_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    machine.advance(db, project.id)  # the worker loop does this regularly
    db.refresh(held)
    assert held.status == TaskStatus.QUEUED and machine.lock_info(db, held) is None


def test_nothing_replaces_a_step_that_is_being_worked_on_by_hand(client, db, project, owner_token):
    owner = _auth(owner_token)
    while True:  # run step by step until a step is waiting that depends on one that already ran
        later = _first_queued(db, project.id)
        done = [t for t in db.query(Task).filter(Task.project_id == project.id, Task.status == TaskStatus.SUCCEEDED)
                if later and WorkflowStage(later.stage) in machine._stages_after(WorkflowStage(t.stage))]
        if done:
            break
        assert run_worker_once(db, worker_id="w")
    earlier = done[-1]
    assert client.post(f"/tasks/{later.id}/lock", json={}, headers=owner).status_code == 200
    restart = {"stage": earlier.stage, "reason": "new idea"}
    response = client.post(f"/projects/{project.id}/restart", json=restart, headers=owner)
    assert response.status_code in (400, 409) and "by hand" in response.json()["detail"], response.text
    db.expire_all()
    assert db.get(Task, later.id).status == TaskStatus.PENDING and db.get(Task, earlier.id).status == TaskStatus.SUCCEEDED
    client.delete(f"/tasks/{later.id}/lock", headers=owner)
    assert client.post(f"/projects/{project.id}/restart", json=restart, headers=owner).status_code == 200


# ─── version compare ──────────────────────────────────────────────────────


def test_compare_lists_every_added_removed_and_changed_field():
    before = {"summary": "v1", "shots": [{"id": 1, "in": 0.0}], "warnings": ["dark"], "gone": True}
    after = {"summary": "v2", "shots": [{"id": 1, "in": 0.5}, {"id": 2, "in": 3.0}], "warnings": ["dark"]}
    result = compare(before, after)
    got = {(c["path"], c["change"]) for c in result["changes"]}
    assert got == {
        ("summary", "changed"), ("shots[0].in", "changed"), ("shots[1].id", "added"), ("shots[1].in", "added"), ("gone", "removed"),
    }
    assert result["unchanged"] == 2  # shots[0].id, warnings[0]
    assert compare(before, before)["total_changes"] == 0


def test_two_versions_of_a_step_can_be_compared_and_other_steps_cannot(client, db, project, viewer_token):
    _drain(db)
    _decide(db, project.id, "editing_plan", WorkflowStage.EDITING_PLAN, machine.ApprovalDecision.REQUEST_CHANGES)
    _drain(db)
    old, new = (db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN))
                .order_by(Task.created_at).all())
    viewer = _auth(viewer_token)
    body = client.get(f"/tasks/{new.id}/compare", params={"other": old.id}, headers=viewer).json()
    assert (body["before_id"], body["after_id"]) == (old.id, new.id) and body["after_version"].endswith(".rev1")
    assert body["total_changes"] == len(body["changes"])
    scan = _latest(db, project.id, WorkflowStage.MEDIA_SCAN)
    assert client.get(f"/tasks/{new.id}/compare", params={"other": scan.id}, headers=viewer).status_code == 422


# ─── licence registry and library ─────────────────────────────────────────


def _asset(db, project, path, *, rights=RightsState.CLEARED, evidence="12_License_Evidence/x.txt", attribution=None,
           sha="a" * 64, **meta):
    asset = ProjectAsset(project_id=project.id, folder=path.split("/")[0], file_path=f"{project.root_path}/{path}", sha256=sha,
                         size=100, rights_state=rights, evidence_pointer=evidence, attribution=attribution, metadata_json=meta)
    db.add(asset)
    db.commit()
    return asset


def test_each_licence_problem_is_reported_and_a_clean_licence_has_none(db, project):
    today = date(2026, 12, 21)
    codes = lambda asset: {w["code"] for w in licence_warnings(asset, today)}  # noqa: E731
    clean = _asset(db, project, "05_Stock_Media/clean.mp4", sha="1" * 64, license_type="owner-owned", expires_at="2027-06-30")
    assert codes(clean) == set()
    assert codes(_asset(db, project, "05_Stock_Media/a.mp4", sha="2" * 64, expires_at="2026-12-01")) == {"expired"}
    soon = _asset(db, project, "05_Stock_Media/b.mp4", sha="3" * 64, expires_at="2027-01-10")
    assert codes(soon) == {"expires_soon"} and "in 20 days" in licence_warnings(soon, today)[0]["message"]
    assert codes(_asset(db, project, "05_Stock_Media/c.mp4", sha="4" * 64, expires_at="next spring")) == {"bad_expiry"}
    assert codes(_asset(db, project, "05_Stock_Media/d.mp4", sha="5" * 64, license_type="CC-BY-NC-4.0",
                        attribution="Jane")) == {"non_commercial"}
    assert codes(_asset(db, project, "05_Stock_Media/e.mp4", sha="6" * 64, evidence=None)) == {"no_evidence"}
    assert codes(_asset(db, project, "05_Stock_Media/f.mp4", sha="7" * 64, license_type="CC-BY-4.0")) == {"no_attribution"}
    unrecorded = _asset(db, project, "05_Stock_Media/g.mp4", sha="8" * 64, rights=RightsState.PENDING, evidence=None)
    assert [w["message"] for w in licence_warnings(unrecorded, today)] == ["no licence recorded yet"]
    # a licence the owner recorded but the rights step has not checked must not be called missing
    unchecked = _asset(db, project, "05_Stock_Media/h.mp4", sha="9" * 64, rights=RightsState.PENDING, license_type="owner-owned")
    assert [w["message"] for w in licence_warnings(unchecked, today)] == ["licence recorded, not yet checked by the rights step"]


def test_licence_registry_lists_problems_first_and_can_hide_the_rest(client, db, project, viewer_token):
    _asset(db, project, "05_Stock_Media/clean.mp4", sha="1" * 64, license_type="owner-owned")
    _asset(db, project, "05_Stock_Media/late.mp4", sha="2" * 64, expires_at="2001-01-01")
    viewer = _auth(viewer_token)
    rows = client.get("/library/licences", headers=viewer).json()
    named = [r["file_name"] for r in rows]
    assert named.index("late.mp4") < named.index("clean.mp4")
    problems = client.get("/library/licences", params={"only_problems": True}, headers=viewer).json()
    assert "clean.mp4" not in {r["file_name"] for r in problems} and "late.mp4" in {r["file_name"] for r in problems}


def test_library_search_filters_and_finds_the_same_file_in_two_projects(client, db, project, tmp_path, viewer_token):
    other = _project_with_clips(db, tmp_path / "q", [_clip(tmp_path / "q" / "02_Raw_Footage" / "z.mp4", seconds=2)], name="Second")
    _asset(db, project, "05_Stock_Media/sunset.mov", sha="f" * 64)
    _asset(db, other, "05_Stock_Media/sunset-copy.mov", sha="f" * 64)
    _asset(db, project, "03_Audio/theme.wav", sha="e" * 64, rights=RightsState.PENDING, evidence=None)
    viewer = _auth(viewer_token)
    found = client.get("/library/assets", params={"q": "SUNSET"}, headers=viewer).json()
    assert found["total"] == 2 and {i["copies"] for i in found["items"]} == {2}
    audio = client.get("/library/assets", params={"kind": "audio"}, headers=viewer).json()["items"]
    assert [i["file_name"] for i in audio] == ["theme.wav"]
    pending = client.get("/library/assets", params={"rights": "PENDING", "folder": "03_Audio"}, headers=viewer).json()
    assert [i["file_name"] for i in pending["items"]] == ["theme.wav"]
    assert client.get("/library/assets", params={"rights": "MAYBE"}, headers=viewer).status_code == 422
    groups = client.get("/library/duplicates", headers=viewer).json()
    sunset = next(g for g in groups if g["sha256"] == "f" * 64)
    assert {f["project_id"] for f in sunset["files"]} == {project.id, other.id}


# ─── LUT library ──────────────────────────────────────────────────────────


def _cube(path, size=2, kind="3D", rows=None, extra=""):
    count = rows if rows is not None else (size ** 3 if kind == "3D" else size)
    body = "\n".join("0.0 0.5 1.0" for _ in range(count))
    path.write_text(f'TITLE "test"\n# a comment\nLUT_{kind}_SIZE {size}\n{extra}{body}\n', encoding="utf-8")
    return path


def test_lut_files_are_checked_and_matched_to_the_recommended_names(client, tmp_path, viewer_token, monkeypatch):
    folder = tmp_path / "luts"
    (folder / "looks").mkdir(parents=True)
    _cube(folder / "Documentary-Natural.cube", size=3)
    _cube(folder / "looks" / "Cinematic-Teal-Orange.cube", size=3, rows=26)  # one row short
    _cube(folder / "film.cube", size=16, kind="1D")
    (folder / "notes.cube").write_text("LUT_3D_SIZE 2\nhello world\n", encoding="utf-8")
    (folder / "readme.txt").write_text("not a LUT", encoding="utf-8")
    monkeypatch.setenv("LUT_LIBRARY_DIR", str(folder))
    from app.config import get_settings
    get_settings.cache_clear()
    try:
        body = client.get("/library/luts", headers=_auth(viewer_token)).json()
    finally:
        monkeypatch.delenv("LUT_LIBRARY_DIR")
        get_settings.cache_clear()
    files = {f["name"]: f for f in body["files"]}
    assert set(files) == {"Documentary-Natural", "Cinematic-Teal-Orange", "film", "notes"}
    assert files["Documentary-Natural"]["ok"] and files["Documentary-Natural"]["type"] == "3D" and files["Documentary-Natural"]["title"] == "test"
    assert files["film"]["ok"] and files["film"]["type"] == "1D"
    assert "needs 27" in files["Cinematic-Teal-Orange"]["problem"]
    assert "unknown keyword" in files["notes"]["problem"]
    recommended = {r["name"]: r for r in body["recommended"]}
    assert recommended["Documentary-Natural"]["available"] and recommended["Documentary-Natural"]["state"] == "file found"
    assert not recommended["Cinematic-Teal-Orange"]["available"] and recommended["Cinematic-Teal-Orange"]["state"].startswith("file is broken")
    assert recommended["Rec709"]["available"] and recommended["Rec709"]["built_in"]


def test_without_a_lut_folder_the_owner_supplied_luts_are_shown_as_missing(tmp_path):
    from app.media.luts import parse_cube, scan_folder

    status = scan_folder(None)
    assert status["folder_exists"] is False and status["files"] == []
    assert {r["state"] for r in status["recommended"] if not r["built_in"]} == {"missing: add the file to the LUT folder"}
    bad = _cube(tmp_path / "x.cube", size=300, rows=1)
    assert "outside" in parse_cube(str(bad))["problem"]
    domain = _cube(tmp_path / "d.cube", size=2, extra="DOMAIN_MIN 1 1 1\nDOMAIN_MAX 0 0 0\n")
    assert "DOMAIN_MIN" in parse_cube(str(domain))["problem"]


# ─── camera profiles ──────────────────────────────────────────────────────


def _tagged_clip(path, *args, trc=None):
    """A dark 2-second clip; `trc` tags its transfer characteristic the way a camera or encoder would."""
    import subprocess

    tag = f",setparams=color_trc={trc}:color_primaries=bt709:colorspace=bt709" if trc else ""

    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=2",
         "-vf", f"eq=brightness=-0.35{tag}", "-c:v", "libx264", "-pix_fmt", "yuv420p", *args, str(path)],
        check=True, timeout=60,
    )
    return str(path)


def test_profiles_come_from_the_files_own_metadata(tmp_path):
    from app.media.camera import detect, detect_file

    rec709 = detect_file(_tagged_clip(tmp_path / "a.mp4", trc="bt709"))
    assert (rec709["profile"], rec709["log"], rec709["confidence"]) == ("Rec.709 (standard)", False, "high")
    hlg = detect_file(_tagged_clip(tmp_path / "b.mp4", trc="arib-std-b67"))
    assert hlg["hdr"] and hlg["log"] is False
    slog = detect_file(_tagged_clip(tmp_path / "c.mov", "-metadata", "comment=Gamma: S-Log3 / S-Gamut3.Cine"))
    assert (slog["profile"], slog["log"], slog["conversion_lut"]) == ("Sony S-Log3", True, "Sony-SLog3")
    unknown = detect_file(_tagged_clip(tmp_path / "d.mp4"))
    assert unknown["log"] is None and unknown["confidence"] == "unknown"
    # words that only look like log curve names are not taken as one
    for text in ("My vlog episode 3", "magic log", "catalog c", "Arri Alexa Mini"):
        assert detect({"format": {"tags": {"title": text}}, "streams": []})["log"] is None, text
    phone = detect({"format": {"tags": {"com.apple.quicktime.make": "Apple", "com.apple.quicktime.model": "iPhone 15 Pro"}},
                    "streams": [{"codec_type": "video"}]})
    assert phone["camera"] == "Apple iPhone 15 Pro" and phone["confidence"] == "low"
    assert detect({"format": {"tags": {"comment": "Apple Log"}}, "streams": []})["profile"] == "Apple Log"


def test_a_log_lut_is_suggested_only_for_footage_that_is_in_that_log_curve():
    from app.media.camera import filter_luts

    rec709 = {"log": False}
    slog3 = {"log": True, "conversion_lut": "Sony-SLog3", "profile": "Sony S-Log3"}
    logc = {"log": True, "conversion_lut": "Alexa-LogC", "profile": "ARRI LogC"}
    unknown = {"log": None}
    suggested = ["Rec709", "Rec709-Log", "Cinematic-Teal-Orange"]
    assert filter_luts(suggested, [rec709]) == ["Rec709", "Cinematic-Teal-Orange"]
    assert filter_luts(suggested, [unknown]) == ["Rec709", "Cinematic-Teal-Orange"]
    assert filter_luts(suggested, [slog3, slog3])[0] == "Sony-SLog3" and "Rec709-Log" not in filter_luts(suggested, [slog3])
    assert "Sony-SLog3" not in filter_luts(suggested, [slog3, rec709])  # mixed: set per clip in Resolve
    assert not {"Sony-SLog3", "Alexa-LogC"} & set(filter_luts(suggested, [slog3, logc]))


def test_dark_standard_footage_no_longer_gets_a_log_lut_and_slog3_footage_gets_its_own(db, tmp_path):
    from app.agents.a04_real import A04Real

    def run(clip):
        return A04Real().produce_output({"brief": {"type": "youtube_essay"}, "media_inventory": [
            {"file_path": clip, "duration_seconds": {"value": 2.0}, "width": {"value": 320}, "sha256": "x"}]})

    dark = run(_tagged_clip(tmp_path / "dark.mp4", trc="bt709"))
    names = [lut["name"] for lut in dark["lut_suggestions"]]
    assert dark["color_correction_plan"]["per_shot"][0]["analysis"]["mean_luminance"]["value"] < 80, "the clip should be dark"
    assert not {"Rec709-Log", "Sony-SLog3", "Alexa-LogC"} & set(names), names
    slog = run(_tagged_clip(tmp_path / "slog.mov", "-metadata", "comment=S-Log3"))
    assert slog["lut_suggestions"][0]["name"] == "Sony-SLog3"
    assert slog["color_correction_plan"]["per_shot"][0]["camera_profile"]["profile"] == "Sony S-Log3"


# ─── backup and restore ───────────────────────────────────────────────────


def _sqlite_db(path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session as OrmSession

    from app.db.models import Base, Project

    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    with OrmSession(engine) as session:
        session.add_all([User(email=f"u{i}@example.com", role=UserRole.VIEWER, hashed_password="x") for i in range(3)])
        session.add(Project(id="p1", name="Kept", slug="kept", type="documentary"))
        session.commit()
    engine.dispose()
    return f"sqlite:///{path.as_posix()}"


def test_a_backup_restores_into_a_new_database_with_the_same_rows(tmp_path):
    import json

    from app.ops.backups import BackupError, RestoreRefused, create_backup, restore_backup

    source = _sqlite_db(tmp_path / "live.db")
    folder = create_backup(source, tmp_path / "backups")
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["tables"]["users"] == 3 and manifest["tables"]["projects"] == 1
    assert create_backup(source, tmp_path / "backups") != folder  # a second backup never reuses the folder

    target = f"sqlite:///{(tmp_path / 'restored.db').as_posix()}"
    report = restore_backup(folder, target)
    assert report["ok"] and report["differences"] == {} and report["rows_restored"] == sum(manifest["tables"].values())
    with pytest.raises(RestoreRefused):
        restore_backup(folder, target)  # never over an existing database
    with pytest.raises(RestoreRefused):
        restore_backup(folder, source)

    manifest["tables"]["users"] = 4  # pretend the backup held a row the restore lacks
    (folder / "manifest.json").write_text(json.dumps(manifest))
    report = restore_backup(folder, f"sqlite:///{(tmp_path / 'second.db').as_posix()}")
    assert not report["ok"] and report["differences"] == {"users": {"backup": 4, "restored": 3}}

    (folder / manifest["dump"]["file"]).write_bytes(b"damaged")
    with pytest.raises(BackupError, match="checksum"):
        restore_backup(folder, f"sqlite:///{(tmp_path / 'third.db').as_posix()}")


def test_the_backup_command_and_the_restore_command(tmp_path, capsys):
    from scripts import backup, restore

    source = _sqlite_db(tmp_path / "live.db")
    assert backup.main(["--database-url", source, "--out", str(tmp_path / "b")]) == 0
    folder = next((tmp_path / "b").iterdir())
    assert restore.main([str(folder), "--target-url", f"sqlite:///{(tmp_path / 'r.db').as_posix()}"]) == 0
    assert restore.main([str(folder), "--target-url", source]) == 1
    assert "restore only into a new file" in capsys.readouterr().err
