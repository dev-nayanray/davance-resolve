"""Phase 12: recovery (a full restore on a clean folder), memory messages, storage report, benchmark, security."""
from __future__ import annotations

import json
import os
import shutil

import pytest
from sqlalchemy import create_engine, text

from app.ops.backups import BackupError, RestoreRefused, _PathMap, create_backup, restore_backup
from app.tests.test_phase11_integration import _check_finished, _create, _drive


def _auth(token):
    return {"Authorization": f"Bearer {token[0]}"}


# ─── Recovery: a full restore on a clean folder ────────────────────────────


def test_a_finished_project_restores_with_its_files_into_a_clean_folder(client, db, owner_token, tmp_path):
    h = _auth(owner_token)
    project = _create(client, h, tmp_path, "photo", "HYBRID", "Restore Shoot")
    log = _drive(client, h, db, [project])[project["id"]]
    _check_finished(db, project, log)
    db.commit()
    source_url = db.get_bind().url.render_as_string(hide_password=False)
    old_root = str(project["root"])

    folder = create_backup(source_url, tmp_path / "backups", with_media=True)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    copied = manifest["media_copy"]
    assert copied["files"] >= 10 and copied["not_found"] == []
    assert [c["original"] for c in copied["copies"]] == [os.path.normpath(old_root)]

    # The machine is gone: the original folder is moved away, so nothing can still point at it by accident.
    shutil.move(old_root, str(tmp_path / "old_machine"))
    clean = tmp_path / "new_machine" / "projects"
    target_url = _new_database_like(source_url, tmp_path / "new_machine")
    try:
        _restore_and_check(folder, target_url, clean, project, log, old_root, tmp_path)
    finally:
        _drop_database(target_url)


def _new_database_like(source_url: str, folder) -> str:
    """A database that does not exist yet, of the same kind as the source (a PostgreSQL backup needs PostgreSQL)."""
    import uuid

    if source_url.startswith("sqlite"):
        folder.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(folder / 'restored.db').as_posix()}"
    base, _name = source_url.rsplit("/", 1)
    return f"{base}/restore_{uuid.uuid4().hex[:12]}"


def _drop_database(url: str) -> None:
    if url.startswith("sqlite"):
        return
    from sqlalchemy import create_engine as make_engine

    base, name = url.rsplit("/", 1)
    admin = make_engine(f"{base}/postgres", isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


def _restore_and_check(folder, target_url, clean, project, log, old_root, tmp_path):
    report = restore_backup(folder, target_url, media_to=clean)

    media = report["media_restore"]
    assert report["ok"], report
    assert report["differences"] == {}
    assert media["copy_mismatches"] == [] and media["old_paths_left"] == 0 and media["paths_rewritten"] > 0
    assert media["files_missing"] == [] and media["checksum_mismatches"] == [] and media["files_checked"] == 4
    assert media["project_folders_missing"] == []

    engine = create_engine(target_url)
    try:
        with engine.connect() as c:
            root, status = c.execute(text("select root_path, status from projects where id = :i"),
                                     {"i": project["id"]}).one()
            assert status == "COMPLETED" and os.path.normpath(root).startswith(os.path.normpath(str(clean)))
            for (path,) in c.execute(text("select file_path from project_assets where project_id = :i"),
                                     {"i": project["id"]}):
                assert os.path.isfile(path) and path.startswith(root)
            outputs = [row[0] for row in c.execute(text("select output_json from agent_outputs"))]
            approvals = c.execute(text("select count(*) from approvals where project_id = :i"),
                                  {"i": project["id"]}).scalar()
    finally:
        engine.dispose()
    assert approvals == len(log["decided"]) or approvals >= 3
    blob = "\n".join(o if isinstance(o, str) else json.dumps(o) for o in outputs)
    assert "old_machine" not in blob
    old_forms = {old_root, old_root.replace("\\", "/"), old_root.replace("\\", "\\\\")}
    assert not any(form.lower() in blob.lower() for form in old_forms)
    zips = [p for p in (str(x) for x in clean.rglob("*.zip"))]
    assert zips, "the delivery ZIP came back with the project"

    with pytest.raises(RestoreRefused):  # never into a folder that has files (checked before any database is made)
        restore_backup(folder, target_url.rsplit("/", 1)[0] + "/never_made" if not target_url.startswith("sqlite")
                       else f"sqlite:///{(tmp_path / 'again.db').as_posix()}", media_to=clean)


def test_a_restore_with_files_needs_a_backup_with_files(tmp_path):
    from app.tests.test_shared_infrastructure import _sqlite_db

    source = _sqlite_db(tmp_path / "live.db")
    folder = create_backup(source, tmp_path / "backups")
    with pytest.raises(BackupError, match="without --with-media"):
        restore_backup(folder, f"sqlite:///{(tmp_path / 'r.db').as_posix()}", media_to=tmp_path / "files")


def test_paths_are_moved_by_whole_folder_names_in_every_spelling():
    paths = _PathMap([(r"C:\shoots\doc", r"D:\restore\doc")])
    assert paths.text(r"C:\shoots\doc\04_Images\a.jpg") == r"D:\restore\doc\04_Images\a.jpg"
    assert paths.text("C:/shoots/doc/a.jpg") == "D:/restore/doc/a.jpg"
    assert paths.text(r'{"p": "C:\\shoots\\doc\\a.jpg"}') == r'{"p": "D:\\restore\\doc\\a.jpg"}'
    assert paths.text(r"C:\shoots\doc 2\a.jpg") == r"C:\shoots\doc 2\a.jpg"  # another folder, left alone
    assert paths.text(r"C:\shoots\documentary\a.jpg") == r"C:\shoots\documentary\a.jpg"
    assert paths.text(r"C:\shoots\doc") == r"D:\restore\doc"
    assert paths.any({"files": [r"C:\shoots\doc\x.png", 3], "root": "C:/shoots/doc"}) == \
        {"files": [r"D:\restore\doc\x.png", 3], "root": "D:/restore/doc"}


# ─── Memory: running out of memory is said plainly and waits for the owner ─


def test_out_of_memory_is_recognised_in_every_form_it_takes():
    from app.ops.disk import OUT_OF_MEMORY, machine_problem, memory_problem_text

    assert machine_problem(MemoryError())[0] == OUT_OF_MEMORY
    paging = OSError(22, "The paging file is too small for this operation to complete")
    paging.winerror = 1455  # how Windows reports it
    assert machine_problem(paging)[0] == OUT_OF_MEMORY
    wrapped = RuntimeError("ffmpeg render failed: Error while filtering: Cannot allocate memory")
    assert machine_problem(wrapped)[0] == OUT_OF_MEMORY
    try:
        try:
            raise MemoryError()
        except MemoryError as inner:
            raise RuntimeError("export failed") from inner
    except RuntimeError as outer:
        assert machine_problem(outer)[0] == OUT_OF_MEMORY
    assert machine_problem(OSError(28, "No space left on device"))[0] == "disk_full"
    assert machine_problem(ValueError("bad value")) is None
    assert memory_problem_text("Error encoding a frame: Generic error") is None  # not claimed without the sign
    message = memory_problem_text("Cannot allocate memory")
    assert "Try again" in message and "Nothing was delivered" in message and "FFMPEG_THREADS" in message


def test_no_memory_in_the_middle_of_the_photo_export_waits_for_the_owner(client, db, owner_token, tmp_path,
                                                                         monkeypatch):
    from app.db.models import Task, TaskStatus
    from app.photo import engine as photo_engine_module
    from app.tests.test_phase11_failures import STOPPED, _run_until_stuck
    from scripts.worker_loop import run_worker_once

    h = _auth(owner_token)
    project = _create(client, h, tmp_path, "photo", "HYBRID", "No Memory Photos")
    real_save = photo_engine_module.save_image

    def save_without_memory(rgb, path, **kwargs):
        if "09_Exports" in path:
            raise MemoryError()
        return real_save(rgb, path, **kwargs)

    monkeypatch.setattr(photo_engine_module, "save_image", save_without_memory)
    stopped = _run_until_stuck(client, h, db, project)
    assert [t["stage_name"] for t in stopped if t["status"] in STOPPED] == ["PHOTO_EXPORT"], stopped
    export = next(t for t in stopped if t["stage_name"] == "PHOTO_EXPORT")
    assert export["status"] == "NEEDS_REVIEW" and export["can_retry"], export
    assert export["error"].startswith("out_of_memory: the computer ran out of memory"), export["error"]
    assert run_worker_once(db, worker_id="w") is False  # not retried by itself
    db.expire_all()
    assert db.get(Task, export["id"]).status == TaskStatus.NEEDS_REVIEW
    assert client.get(f"/projects/{project['id']}/photos/download", headers=h).status_code == 409
    monkeypatch.setattr(photo_engine_module, "save_image", real_save)  # memory is back
    assert client.post(f"/tasks/{export['id']}/retry", headers=h).status_code == 200
    logs = _drive(client, h, db, [project])
    _check_finished(db, project, {"decided": ["PHOTO_PLAN_APPROVAL", "PHOTO_EDIT_APPROVAL"]
                                  + logs[project["id"]]["decided"], "started": []})


# ─── Storage: where the space goes; nothing is ever deleted ────────────────


def test_the_storage_report_shows_sizes_and_what_could_be_cleaned_without_deleting(db, tmp_path):
    from app.db.models import Project, ProjectStatus, Render, RenderStatus
    from app.ops.storage import storage_report

    def project(name, kind):
        root = tmp_path / name
        for folder, size in (("02_Raw_Footage", 5000), ("08_Proxy_Media", 3000), ("09_Exports", 2000)):
            (root / folder).mkdir(parents=True)
            (root / folder / "f.bin").write_bytes(b"x" * size)
        db.add(Project(id=name, name=name, slug=name, type=kind, root_path=str(root), status=ProjectStatus.COMPLETED))
        return root

    video = project("film", "documentary")
    photo = project("shoot", "photo")
    failed = video / "09_Exports" / "film_v01.mp4"
    failed.write_bytes(b"y" * 700)
    db.add(Render(project_id="film", preset="youtube_16x9", file_path=str(failed), filename=failed.name, version=1,
                  status=RenderStatus.FAILED, idempotency_key="storage-test-1"))
    db.commit()
    before = sorted(str(p) for p in tmp_path.rglob("*"))

    report = storage_report(db.get_bind().url.render_as_string(hide_password=False))
    by_name = {p["project"]: p for p in report["projects"]}
    assert by_name["film"]["bytes"] == 10700 and by_name["film"]["by_folder"]["02_Raw_Footage"] == 5000
    reasons = {c["why"].split(";")[0]: c["bytes"] for c in by_name["film"]["could_be_cleaned"]}
    assert reasons == {"proxies of a finished project": 3000, "a render that ended FAILED": 700}
    assert by_name["shoot"]["could_be_cleaned"] == []  # photo previews are used by the Photos page
    assert report["could_be_cleaned_bytes"] == 3700 and report["disks"]
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before  # nothing was deleted


# ─── Memory: the colour step works in place, with exactly the same result ──


def _apply_cdl_before_phase12(rgb, cdl):
    import numpy as np

    slope, offset, power = (np.array(cdl[k], np.float32) for k in ("slope", "offset", "power"))
    out = np.clip(rgb * slope + offset, 0.0, 1.0) ** power
    y = (out * np.array([0.2126, 0.7152, 0.0722], np.float32)).sum(axis=2, keepdims=True)
    return np.clip(y + float(cdl["saturation"]) * (out - y), 0.0, 1.0)


def test_the_in_place_colour_step_gives_exactly_the_same_picture():
    import numpy as np

    from app.photo import recipe as rc

    rng = np.random.default_rng(12)
    for _ in range(25):
        rgb = rng.random((61, 89, 3), dtype=np.float32)
        before = rgb.copy()
        cdl = {"slope": list(rng.uniform(0.5, 1.6, 3)), "offset": list(rng.uniform(-0.15, 0.15, 3)),
               "power": list(rng.uniform(0.6, 1.5, 3)), "saturation": float(rng.uniform(0.0, 2.0))}
        new = rc.apply_cdl(rgb, cdl)
        assert new.dtype == np.float32 and np.array_equal(new, _apply_cdl_before_phase12(rgb, cdl))
        assert np.array_equal(rgb, before)  # the input picture is never changed


def test_saving_a_photo_gives_exactly_the_same_file_content(tmp_path):
    import numpy as np
    from PIL import Image

    from app.photo.engine import save_image

    rng = np.random.default_rng(5)
    rgb = rng.uniform(-0.1, 1.1, (50, 70, 3)).astype(np.float32)
    save_image(rgb, str(tmp_path / "a.png"), fmt="png")
    expected = (np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8)  # the formula before Phase 12
    assert np.array_equal(np.asarray(Image.open(tmp_path / "a.png").convert("RGB")), expected)


# ─── Security: every route refuses a request without credentials ──────────

PUBLIC_ROUTES = {
    ("GET", "/health"), ("GET", "/health/ready"),  # for monitoring
    ("POST", "/auth/login"), ("POST", "/auth/logout"),  # signing in and out
    ("GET", "/media/preview"),  # the signed link is the permission (checked below)
}


def test_every_route_refuses_a_request_without_credentials(client):
    import re

    refused, public, other = 0, set(), []
    for raw, operations in client.app.openapi()["paths"].items():
        path = re.sub(r"\{[^}]+\}", "1", raw)
        for method in operations:
            answer = client.request(method.upper(), path, json={})
            if (method.upper(), raw) in PUBLIC_ROUTES:
                public.add((method.upper(), raw))
            elif answer.status_code in (401, 403):
                refused += 1
            else:
                other.append((method.upper(), raw, answer.status_code))
    assert other == []  # nothing else answers a stranger, not even with a validation error
    assert public == PUBLIC_ROUTES and refused >= 90


def test_machine_endpoints_refuse_a_wrong_token_before_reading_the_body(client):
    wrong = {"X-Service-Token": "not-the-token"}
    for method, path in (("POST", "/controller/result"), ("POST", "/controller/heartbeat"),
                         ("GET", "/controller/pending_commands"), ("POST", "/projects/1/publishing/result")):
        answer = client.request(method, path, json={"nonsense": True}, headers=wrong)
        assert answer.status_code == 401, (path, answer.status_code, answer.text)


def test_a_changed_or_expired_preview_link_is_refused(client, tmp_path):
    from urllib.parse import parse_qs, urlparse

    from app.media.preview import sign

    picture = tmp_path / "p.jpg"
    picture.write_bytes(b"\xff\xd8\xff\xe0 jpeg")
    link = sign(str(picture))
    assert client.get(link).status_code == 200
    query = {k: v[0] for k, v in parse_qs(urlparse(link).query).items()}
    other = sign(str(tmp_path / "secret.jpg"))
    forged = {**query, "p": parse_qs(urlparse(other).query)["p"][0]}  # another file with this file's signature
    assert client.get("/media/preview", params=forged).status_code == 403
    assert client.get("/media/preview", params={**query, "e": int(query["e"]) + 3600}).status_code == 403
    expired = sign(str(picture), seconds=-5)
    assert client.get(expired).status_code == 403


@pytest.mark.parametrize("change,message", [
    ({"CORS_ORIGINS": "*"}, "CORS_ORIGINS contains '*'"),
    ({"CORS_ORIGINS": "https://studio.example.com,https://*.example.com"}, "CORS_ORIGINS contains '*'"),
    ({"AUTH_COOKIE_SECURE": "false"}, "AUTH_COOKIE_SECURE is false"),
])
def test_production_refuses_open_cors_or_insecure_cookies(monkeypatch, capsys, change, message):
    from app.config import Settings, _validate_production_secrets, get_settings

    safe = {"APP_ENV": "production", "JWT_SECRET": "j" * 48, "CONTROLLER_SERVICE_TOKEN": "c" * 48,
            "DATABASE_URL": "postgresql+psycopg://u:p@db/davance", "CORS_ORIGINS": "https://studio.example.com"}
    for key, value in {**safe, **change}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False) if "AUTH_COOKIE_SECURE" not in change else None
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit):
            _validate_production_secrets(Settings())
        assert message in capsys.readouterr().err
        for key, value in safe.items():  # the same settings without the change are accepted
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
        _validate_production_secrets(Settings())
    finally:
        get_settings.cache_clear()


# ─── Benchmark: advice only from measured numbers, only for the production machine ──


def _bench_report(render=2.0, proxy=5.0, photo=1.5, free_gb=8.0, free_pct=40.0, write=900.0, photo_ok=True):
    return {
        "started_at": "now", "production_machine": "Mac mini",
        "machine": {"system": "macOS", "processor": "M", "cpu_cores": 10, "cpu_threads": 10, "cpu_mhz": None,
                    "memory_total_gb": 16, "memory_free_gb": free_gb, "disk_total_gb": 1000, "disk_free_gb": 400,
                    "disk_free_percent": free_pct, "python": "3.12", "ffmpeg": "ffmpeg 8"},
        "results": {"render": [{"ok": True, "realtime": render, "preset": "ultrafast", "threads": 0, "seconds": 1,
                                "peak_memory_mb": 400}],
                    "proxy": {"ok": True, "realtime": proxy, "seconds": 1, "peak_memory_mb": 300},
                    "photo": ({"ok": True, "seconds_per_photo": photo, "seconds": 3, "peak_memory_mb": 700} if photo_ok
                              else {"ok": False, "error": "MemoryError: ", "seconds": 1, "peak_memory_mb": 900}),
                    "disk": {"ok": True, "write_mb_s": write, "read_mb_s": 2000, "seconds": 1, "peak_memory_mb": 0}},
    }


def test_the_benchmark_advises_only_from_measured_numbers():
    from app.ops.benchmark import advice, markdown

    good = _bench_report()
    verdict = advice(good)
    assert all(c["met"] for c in verdict["checks"].values())
    assert verdict["summary"].startswith("Every target is met")

    slow = advice(_bench_report(render=0.6, free_gb=1.0))
    assert slow["summary"].startswith("Below target: render_realtime, free_memory_gb")
    assert "a setting" in slow["summary"]  # a setting is looked at before buying anything

    failed = _bench_report(photo_ok=False)
    verdict = advice(failed)
    assert verdict["checks"]["photo_seconds"]["met"] is None  # a failed measurement is never guessed
    assert "Not all targets could be measured: photo_seconds" in verdict["summary"]
    failed["advice"] = verdict
    assert "FAILED: MemoryError" in markdown(failed)


def test_a_failed_measurement_is_a_result_not_a_crash():
    from app.ops.benchmark import measured

    def broken():
        raise RuntimeError("ffmpeg is missing")

    result = measured(broken)
    assert result["ok"] is False and "ffmpeg is missing" in result["error"] and result["seconds"] >= 0
    assert measured(lambda: {"n": 1}) | {"seconds": 0, "peak_memory_mb": 0} == {"n": 1, "ok": True, "seconds": 0,
                                                                                 "peak_memory_mb": 0}
