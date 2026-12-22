"""Phase 10 in Resolve mode: the photo agents drive the real controller adapter on the strict Resolve stand-in.

This proves the commands, their payloads and the checks around them. It says nothing about a real Resolve: the
stand-in is not Resolve, and the real Photo page needs Resolve Studio on the workstation (NOT VERIFIED here).
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from types import ModuleType

import pytest
from PIL import Image

from app.agents.photo_agents import (
    A13PhotoIntake,
    A14PhotoRetouch,
    A15PhotoColor,
    A16PhotoComposite,
    A17PhotoDesign,
    A18PhotoQC,
)
from app.photo import recipe as rc
from app.photo import runner
from app.photo.engine import PhotoEngineError, ResolvePhotoEngine
from app.tests.test_phase10 import FACE, _input, _rows, _run, faces_known, shoot  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "resolve_controller"))
import fake_resolve  # noqa: E402
from controller import adapter as ad  # noqa: E402
from controller.paths import PathMap, localize_comp  # noqa: E402

PROJECT = "Spring Shoot"


def _report(features):
    return {
        "schema_version": ad.REPORT_SCHEMA_VERSION, "status": "PASS",
        "resolve": {"version": "21.2.2", "version_fields": [21, 2, 2], "edition": fake_resolve.PRODUCT_NAME,
                    "studio": True},
        "checks": [{"name": n, "status": "PASS"} for n in ad.REQUIRED_CHECKS],
        "features": features,
    }


def _adapter(tmp_path, monkeypatch, photo_status="PASS"):
    if not fake_resolve.has_ffmpeg():
        pytest.skip("ffmpeg and ffprobe are needed")
    resolve = fake_resolve.Resolve(version=(21, 2, 2, 9, ""))
    module = ModuleType("DaVinciResolveScript")
    module.scriptapp = lambda name: resolve
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", module)
    features = {n: {"status": "PASS"} for n in ad.OPTIONAL_FEATURES}
    features["photo"] = {"status": photo_status}
    verified = tmp_path / "verified.json"
    verified.write_text(json.dumps(_report(features)), encoding="utf-8")
    adapter = ad.ResolveAdapter(str(verified), str(tmp_path / "archive"))
    assert adapter.connect()
    return resolve, adapter


def _engine(adapter, sent):
    base = {"project_id": "p", "project_name": PROJECT, "expected_project_name": PROJECT}

    def run_command(command, *, critical=True, key="", **payload):
        sent.append(command)
        result = adapter.execute(str(uuid.uuid4()), command, {**base, **payload, "critical": critical})
        if not result.ok:
            raise PhotoEngineError(result.error or command)
        return result.value or {}

    return ResolvePhotoEngine(run_command, poll_seconds=0.01, sleep=lambda s: None)


def test_the_photo_agents_work_through_the_controller_on_the_stand_in(shoot, faces_known, tmp_path, monkeypatch):
    resolve, adapter = _adapter(tmp_path, monkeypatch)
    sent = []
    engine = _engine(adapter, sent)
    sha = shoot["sha"]
    choices = {sha["portrait"]: {"background": "colour:#2040ff", "crop": "4:5"}, sha["cast"]: {"look": "black_and_white"},
               "*": {"formats": ["instagram_square"], "text": "Spring"}}
    data = {**_input(shoot, choices, only=["good", "cast", "portrait"]), "_photo_engine": engine}
    out = {"photo_intake": _run(A13PhotoIntake(), data)}
    assert out["photo_intake"]["engine"] == "resolve"
    project = resolve.GetProjectManager().GetCurrentProject()
    assert project.GetName() == PROJECT  # opened (created) by name, then checked before every command
    album = project.GetPhotoAlbumByIndex(1)
    assert album.GetName() == "photos" and len(album.GetPhotoList()) == 3
    for stage, agent in (("photo_color", A15PhotoColor()), ("photo_retouch", A14PhotoRetouch()),
                         ("photo_composite", A16PhotoComposite()), ("photo_design", A17PhotoDesign())):
        out[stage] = _run(agent, {**data, **out})
    items = {Path(i.GetMediaPoolItem().GetClipProperty("File Path")).name: i for i in album.GetPhotoList()}

    # Every step is its own colour version; nothing earlier is overwritten.
    portrait = items["h_portrait.jpg"]
    assert {"davance-v1-color", "davance-v1-retouch", "davance-v1-composite", "davance-v1-final"} <= set(
        portrait.GetVersionNameList())
    recipe = next(r for r in out["photo_design"]["recipes"] if r["file"] == "h_portrait.jpg")
    assert portrait.GetCDL(1)["Slope"] == rc.cdl_strings(recipe["color"]["cdl"])["Slope"]
    props = portrait.GetProperties()
    assert props["SourceCroppingEnabled"] is True and props["CropRatio"] == "PHOTO_CROP_RATIO_4X5"
    assert props["CropLeft"] + props["CropRight"] > 0  # 4:5 from a 4:3 photo cuts the sides
    assert any(e.GetInfo()["name"] == "Face Refinement" for e in portrait.GetEffects("ofx"))
    assert {"h_portrait_composite", "design_instagram_square"} <= set(portrait.GetFusionCompNameList())
    assert items["d_cast.jpg"].GetProperties()["SourceLookType"] == "PHOTO_LOOK_BW"
    # The previews are Resolve's own pictures of each version.
    preview = _rows(out["photo_design"])["portrait"]["preview"]
    w, h = Image.open(preview).size
    assert abs(w / h - 4 / 5) < 0.01

    # Export: an album of just these photos, rendered by Resolve, each file matched back to its photo.
    exported = runner.export({**data, **out}, engine)
    assert exported["engine"] == "resolve" and len(exported["files"]) == 3
    assert {f["photo"] for f in exported["files"]} == {sha["good"], sha["cast"], sha["portrait"]}
    assert any("manual step" in n for n in exported["notes"])  # designs are exported by hand from Resolve
    assert project.GetPhotoAlbumByIndex(2).GetName() == "photos export v1"
    qc = _run(A18PhotoQC(), {**data, **out, "photo_export": exported})
    rows = {r["photo"]: r for r in qc["photos"]}
    assert all(o["unchanged"] for o in qc["originals"])
    assert rows[sha["good"]]["checks"]["matches_approved"]["ok"] is True  # Resolve's export matches its preview
    # Resolve's photo export has no colour-profile setting; QC says so instead of passing it silently.
    assert rows[sha["good"]]["checks"]["icc"]["ok"] is False and rows[sha["good"]]["verdict"] == "check"
    # The commands that ran, in order; there is no delete among them.
    assert sent[:3] == ["open_project", "photo_album", "photo_preview"]
    assert {"photo_apply", "photo_export", "photo_export_status"} <= set(sent)
    assert not any("delete" in c for c in sent)


def test_photo_commands_are_refused_until_the_probe_checked_the_photo_page(tmp_path, monkeypatch, shoot):
    _, adapter = _adapter(tmp_path, monkeypatch, photo_status="NOT_TESTED")
    result = adapter.execute("c1", "photo_album", {"expected_project_name": PROJECT, "album_name": "photos",
                                                   "photos": [{"path": shoot["photos"]["good"]}]})
    assert not result.ok and result.error.startswith("unsupported: photo")
    assert "Photo page" in result.value["manual_steps"][0]


def test_an_export_never_overwrites_files(tmp_path, monkeypatch, shoot):
    resolve, adapter = _adapter(tmp_path, monkeypatch)
    engine = _engine(adapter, [])
    target = tmp_path / "exports"
    target.mkdir()
    (target / "already_here.jpg").write_bytes(b"x")
    recipe = {**rc.new_recipe({"sha256": shoot["sha"]["good"], "file": "a_good.jpg", "path": shoot["photos"]["good"]}),
              "album": "photos"}
    with pytest.raises(PhotoEngineError, match="folder that has files"):
        engine.export([recipe], {"format": "jpeg", "bit_depth": 8, "quality": 90}, str(target))
    assert os.listdir(target) == ["already_here.jpg"]


def test_compositions_are_localised_as_a_copy(tmp_path):
    from app.photo import fusion

    matte = "/srv/projects/shoot/07_Resolve_Project/photo/v1/a_matte.png"
    comp = fusion.write(str(tmp_path / "a_composite.comp"), {"matte": matte, "background_colour": [1, 1, 1]})
    original = Path(comp).read_text(encoding="utf-8")
    local = localize_comp(comp, PathMap([("/srv/projects", "D:/Projects")]))
    assert local != comp and Path(comp).read_text(encoding="utf-8") == original  # the original is untouched
    [found] = fusion.referenced_files(Path(local).read_text(encoding="utf-8"))
    assert found.replace("\\", "/") == "D:/Projects/shoot/07_Resolve_Project/photo/v1/a_matte.png"
