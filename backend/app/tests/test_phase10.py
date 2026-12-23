"""Phase 10: Agents 13-18, photo projects. Every photo here is generated with a known fault; none is a real photo.

Originals are fingerprinted before and after; previews, layers and exports are checked as files.
"""
from __future__ import annotations

import hashlib
import io
import os
import zipfile

import cv2
import numpy as np
import pytest
from PIL import Image, ImageCms

from app.agents.photo_agents import (
    A13PhotoIntake,
    A14PhotoRetouch,
    A15PhotoColor,
    A16PhotoComposite,
    A17PhotoDesign,
    A18PhotoQC,
)
from app.db.models import ProjectAsset, Task
from app.media import engine as media_engine
from app.photo import analysis, fusion, qc
from app.photo import recipe as rc
from app.photo import runner
from app.photo.choices import ALL
from app.photo.engine import LocalPhotoEngine
from app.workflow import machine
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus
from scripts.worker_loop import run_worker_once

FACE = {"x": 0.38, "y": 0.2, "w": 0.24, "h": 0.34}


# ─── Generated photos ───────────────────────────────────────────────────────


def _scene(seed: int, w: int = 1200, h: int = 900) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.float32)
    img[:] = np.linspace(0.35, 0.6, h)[:, None, None]
    for _ in range(60):
        colour = tuple(float(v) for v in rng.uniform(0.15, 0.85, 3))
        cv2.circle(img, (int(rng.integers(0, w)), int(rng.integers(0, h))), int(rng.integers(10, 90)), colour, -1)
    for _ in range(40):
        colour = tuple(float(v) for v in rng.uniform(0.1, 0.9, 3))
        x, y = int(rng.integers(0, w - 100)), int(rng.integers(0, h - 100))
        cv2.rectangle(img, (x, y), (x + int(rng.integers(20, 120)), y + int(rng.integers(20, 120))), colour, 2)
    img += rng.normal(0, 0.01, img.shape).astype(np.float32)
    return np.clip(img, 0, 1)


def _portrait(seed: int) -> np.ndarray:
    """A plain background with a 'person': a body, and a face with fine skin texture inside FACE."""
    h, w = 900, 1200
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.float32)
    img[:] = (0.55, 0.62, 0.55)
    cv2.rectangle(img, (int(w * 0.3), int(h * 0.5)), (int(w * 0.7), h), (0.25, 0.3, 0.5), -1)
    cx, cy = int((FACE["x"] + FACE["w"] / 2) * w), int((FACE["y"] + FACE["h"] / 2) * h)
    axes = (int(FACE["w"] * w / 2), int(FACE["h"] * h / 2))
    cv2.ellipse(img, (cx, cy), axes, 0, 0, 360, (0.82, 0.62, 0.5), -1)
    skin = np.zeros((h, w), np.uint8)
    cv2.ellipse(skin, (cx, cy), axes, 0, 0, 360, 255, -1)
    texture = rng.normal(0, 0.035, (h, w, 1)).astype(np.float32)
    img = np.where(skin[..., None] > 0, img + texture, img)
    for ex in (-0.35, 0.35):  # eyes
        cv2.circle(img, (int(cx + ex * axes[0]), int(cy - 0.2 * axes[1])), 10, (0.1, 0.08, 0.06), -1)
    return np.clip(img, 0, 1)


def _write(path, rgb, camera=("Davance", "TestCam"), taken="2026:12:20 10:00:00"):
    img = Image.fromarray((np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8))
    exif = Image.Exif()
    if camera:
        exif[0x010F], exif[0x0110] = camera
        sub = exif.get_ifd(0x8769)
        sub[0x9003] = taken
        sub[0x829D] = 2.8   # FNumber
        sub[0x8827] = 200   # ISO
    img.save(path, quality=95, exif=exif.tobytes() if camera else b"")
    return str(path)


def _sha(path) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


@pytest.fixture
def shoot(tmp_path):
    """A project folder with seven generated photos, each with one known fault (or none)."""
    root = tmp_path / "shoot"
    media_engine.init_project_folders(str(root))
    images = root / "04_Images"
    good = _scene(1)
    with_object = _scene(8)
    cv2.rectangle(with_object, (100, 100), (220, 220), (1.0, 0.0, 0.0), -1)  # a red sign to remove
    photos = {
        "good": _write(images / "a_good.jpg", good),
        "blurred": _write(images / "b_blurred.jpg", cv2.GaussianBlur(_scene(2), (0, 0), 9)),
        "dark": _write(images / "c_dark.jpg", _scene(3) * 0.3),
        "cast": _write(images / "d_cast.jpg", _scene(4) * np.array([1.0, 0.95, 0.7], np.float32),
                       camera=("Davance", "WarmCam")),
        "cast2": _write(images / "e_cast2.jpg", _scene(5) * np.array([1.0, 0.95, 0.72], np.float32),
                        camera=("Davance", "WarmCam"), taken="2026:12:20 10:20:00"),
        "noisy": _write(images / "f_noisy.jpg", np.clip(
            _scene(6) + np.random.default_rng(3).normal(0, 0.07, (900, 1200, 3)).astype(np.float32), 0, 1)),
        "dup": _write(images / "g_dup.jpg", cv2.GaussianBlur(good, (0, 0), 1.2)),
        "portrait": _write(images / "h_portrait.jpg", _portrait(7)),
        "object": _write(images / "i_object.jpg", with_object, camera=None),
    }
    files = [{"id": i, "folder": "04_Images", "file_path": p, "sha256": _sha(p), "is_proxy": False}
             for i, p in enumerate(photos.values())]
    folder_paths = {f: str(root / f) for f in media_engine.PROJECT_FOLDERS}
    before = {p: (_sha(p), os.stat(p).st_mtime_ns) for p in photos.values()}
    return {"root": root, "photos": photos, "files": files, "folder_paths": folder_paths, "before": before,
            "sha": {k: _sha(p) for k, p in photos.items()}}


def _input(shoot, choices=None, version="v1", only=None, **upstream):
    files = [f for f in shoot["files"] if only is None or f["file_path"] in [shoot["photos"][k] for k in only]]
    return {"project_id": "test-photos", "input_version": version, "brief": {"name": "Test shoot", "type": "photo"},
            "files": files, "assets": files, "folder_paths": shoot["folder_paths"],
            "project_root": str(shoot["root"]), "photo_choices": choices or {}, **upstream}


def _run(agent, data):
    result = agent.run(data)
    assert result.ok, result.error
    return result.output_json


def _rows(out):
    return {os.path.splitext(r["file"])[0].split("_", 1)[1]: r for r in out["photos"]}


def _pipeline(shoot, choices=None, only=None, upto="design"):
    data = _input(shoot, choices, only=only)
    out = {"photo_intake": _run(A13PhotoIntake(), data)}
    out["photo_color"] = _run(A15PhotoColor(), {**data, **out})
    if upto == "color":
        return data, out
    out["photo_retouch"] = _run(A14PhotoRetouch(), {**data, **out})
    out["photo_composite"] = _run(A16PhotoComposite(), {**data, **out})
    out["photo_design"] = _run(A17PhotoDesign(), {**data, **out})
    return data, out


def _originals_unchanged(shoot):
    for path, (sha, mtime) in shoot["before"].items():
        assert (_sha(path), os.stat(path).st_mtime_ns) == (sha, mtime), path


@pytest.fixture
def faces_known(monkeypatch):
    """As if the free face model were installed and found the face where the generated portrait has it."""
    monkeypatch.setattr(analysis, "faces", lambda rgb: [dict(FACE)])


# ─── Agent 13 ───────────────────────────────────────────────────────────────


def test_intake_fingerprints_measures_and_never_touches_originals(shoot, monkeypatch):
    monkeypatch.delenv(analysis.FACE_MODEL_ENV, raising=False)  # this test is about a PC without the face model
    out = _run(A13PhotoIntake(), _input(shoot))
    assert len(out["photos"]) == 9 and out["engine"] == "local"
    for row in out["photos"]:
        path = next(p for p in shoot["photos"].values() if os.path.basename(p) == row["file"])
        assert row["photo"] == row["fingerprint"] == _sha(path)
        assert row["measurements"]["noise_measured_on"].startswith("the middle of the photo at full resolution")
        assert row["preview"].startswith(os.path.join(shoot["folder_paths"]["08_Proxy_Media"], "photo"))
        assert Image.open(row["preview"]).size == (1200, 900)  # under the 1600 preview limit: kept as it is
    assert len(out["recipes"]) == 9 and out["recipes"][0]["made_by"] == []
    assert any("Faces were not measured" in n for n in out["notes"])  # the face model is not installed
    assert "Made by the local engine" in " ".join(out["notes"])
    _originals_unchanged(shoot)


@pytest.mark.skipif(analysis.face_model_path() is None, reason="the YuNet face model is not installed (PHOTO_FACE_MODEL)")
def test_the_installed_face_model_loads_and_finds_no_face_in_a_scene_without_people():
    """Runs only where the free YuNet model is installed: the model loads and answers (a list, not 'not measured')."""
    assert analysis.faces(_scene(1)) == []


def test_metadata_comes_from_the_file(shoot):
    meta = analysis.read_metadata(shoot["photos"]["good"])
    assert meta["camera"] == "Davance TestCam" and meta["taken"] == "2026:12:20 10:00:00"
    assert (meta["aperture"], meta["iso"], meta["width"], meta["height"]) == (2.8, 200, 1200, 900)
    bare = analysis.read_metadata(shoot["photos"]["object"])
    assert bare["camera"] is None and bare["taken"] is None  # missing stays missing; never guessed
    fake_raw = shoot["root"] / "04_Images" / "z_camera.CR3"
    fake_raw.write_bytes(b"not developed here")
    raw = analysis.read_metadata(str(fake_raw))
    assert raw["raw"] is True and "Resolve" in raw["note"] and "camera" not in raw


def test_each_test_photo_gets_the_right_verdict(shoot):
    rows = _rows(_run(A13PhotoIntake(), _input(shoot)))
    assert rows["good"]["verdict"] == "keep" and rows["good"]["problems"] == []
    assert rows["blurred"]["verdict"] == "reject" and rows["blurred"]["kept"] is False
    assert "blurred" in rows["blurred"]["problems"][0]
    assert rows["dark"]["verdict"] == "keep" and rows["dark"]["needs"][0].startswith("exposure +")  # dark, not soft
    assert rows["dark"]["measurements"]["white_balance"]["cast"] == "neutral"
    assert rows["cast"]["measurements"]["white_balance"]["cast"] == "warm"
    assert rows["noisy"]["verdict"] == "check" and any("noisy" in p for p in rows["noisy"]["problems"])
    assert rows["dup"]["duplicate_of"] == "a_good.jpg" and rows["dup"]["verdict"] == "check"
    assert "duplicate_of" not in rows["good"]


def test_your_choices_win_over_the_agents(shoot):
    sha = shoot["sha"]
    choices = {sha["blurred"]: {"keep": "keep"}, sha["good"]: {"keep": "leave_out"}, sha["cast"]: {"exposure": 1.0}}
    data, out = _pipeline(shoot, choices, upto="color")
    rows = _rows(out["photo_intake"])
    assert rows["blurred"]["kept"] is True and rows["blurred"]["keep_reason"] == "you kept it"
    assert rows["good"]["kept"] is False and rows["good"]["verdict"] == "left_out"
    colour = _rows(out["photo_color"])
    assert "good" not in colour  # left out: no colour, no export
    assert colour["cast"]["cdl"]["slope"][1] == rc.stops_to_slope(1.0)  # your +1 stop (green has no white balance)
    assert "exposure +1.00 stops (your choice)" in colour["cast"]["reasons"]


# ─── Agent 15 ───────────────────────────────────────────────────────────────


def test_colour_moves_toward_neutral_and_a_series_matches(shoot):
    sha = shoot["sha"]
    _, out = _pipeline(shoot, upto="color")
    colour = _rows(out["photo_color"])
    before = _rows(out["photo_intake"])["cast"]["measurements"]["white_balance"]["cast_blue_pct"]
    after = analysis.white_balance(analysis.load_rgb(colour["cast"]["preview"]))["cast_blue_pct"]
    assert before < -20 and before / 2 - 6 < after < before / 2 + 6  # half way to neutral by default: warm stays warm
    # The two photos of the same series (same camera, same hour) get the same white balance.
    assert colour["cast"]["cdl"]["slope"] == colour["cast2"]["cdl"]["slope"]
    # The dark photo is brighter, the neutral one untouched.
    dark_after = analysis.exposure(analysis.load_rgb(colour["dark"]["preview"]))["median"]
    assert dark_after > _rows(out["photo_intake"])["dark"]["measurements"]["exposure"]["median"] + 0.08
    assert colour["good"]["cdl"] == rc.identity_cdl() and colour["good"]["reasons"] == []
    # Neutral on request: nearly all the cast goes.
    _, out = _pipeline(shoot, {sha["cast"]: {"color": "neutral"}}, upto="color")
    neutral = analysis.white_balance(analysis.load_rgb(_rows(out["photo_color"])["cast"]["preview"]))
    assert abs(neutral["cast_blue_pct"]) < 8
    # As shot on request: nothing changes.
    _, out = _pipeline(shoot, {ALL: {"color": "as_shot"}}, upto="color")
    assert _rows(out["photo_color"])["cast"]["cdl"] == rc.identity_cdl()


def test_golden_hour_light_is_kept_by_default_and_lamp_light_is_not(tmp_path):
    """The default keeps warm light taken early or late in the day; at night, or very orange, it is still corrected."""
    root = tmp_path / "golden"
    media_engine.init_project_folders(str(root))
    images = root / "04_Images"
    warm = np.array([1.0, 0.95, 0.68], np.float32)  # blue about 30 % under green, as late sun
    photos = {  # one camera each, so each photo is its own series
        "golden": _write(images / "a_golden.jpg", _scene(11) * warm, ("Davance", "CamA"), "2026:10:20 16:30:00"),
        "night": _write(images / "b_night.jpg", _scene(12) * warm, ("Davance", "CamB"), "2026:10:20 21:00:00"),
        "orange": _write(images / "c_orange.jpg", _scene(13) * np.array([1.0, 0.9, 0.45], np.float32),
                         ("Davance", "CamC"), "2026:10:20 16:40:00"),
    }
    files = [{"id": i, "folder": "04_Images", "file_path": p, "sha256": _sha(p), "is_proxy": False}
             for i, p in enumerate(photos.values())]
    shoot = {"root": root, "photos": photos, "files": files,
             "folder_paths": {f: str(root / f) for f in media_engine.PROJECT_FOLDERS}}
    _, out = _pipeline(shoot, upto="color")
    measured = {k: r["measurements"]["white_balance"] for k, r in _rows(out["photo_intake"]).items()}
    assert measured["golden"]["cast"] == measured["night"]["cast"] == "warm"
    assert -40 < measured["golden"]["cast_blue_pct"] < -20 and measured["orange"]["cast_blue_pct"] < -40
    colour = _rows(out["photo_color"])
    # Golden hour: kept exactly as shot, and said so.
    assert colour["golden"]["cdl"] == rc.identity_cdl()
    assert any("warm light kept as shot" in why and "16h" in why for why in colour["golden"]["reasons"])
    assert out["photo_color"]["summary"] == ("Colour set for 3 photo(s); 2 changed, the rest kept as shot "
                                             "(1 for their golden-hour light).")
    # The same light at 21:00 (lamps) and very orange light at 16:40 are still corrected, as before (half way; the
    # gains are limited, so a very strong cast moves less than half).
    for key in ("night", "orange"):
        after = analysis.white_balance(analysis.load_rgb(colour[key]["preview"]))["cast_blue_pct"]
        assert colour[key]["cdl"] != rc.identity_cdl() and after > measured[key]["cast_blue_pct"] + 4, key
        assert any("half way" in why for why in colour[key]["reasons"]), key
    night_after = analysis.white_balance(analysis.load_rgb(colour["night"]["preview"]))["cast_blue_pct"]
    assert night_after > measured["night"]["cast_blue_pct"] / 2 - 6
    # Your choice wins: 'neutral' corrects the golden-hour photo too.
    _, out = _pipeline(shoot, {ALL: {"color": "neutral"}}, upto="color")
    neutral = analysis.white_balance(analysis.load_rgb(_rows(out["photo_color"])["golden"]["preview"]))
    assert abs(neutral["cast_blue_pct"]) < abs(measured["golden"]["cast_blue_pct"]) / 2  # gains are limited to 1.25


# ─── Agent 14 ───────────────────────────────────────────────────────────────


def test_retouching_keeps_the_skin_texture(shoot, faces_known, monkeypatch):
    _, out = _pipeline(shoot, only=["portrait"])
    row = _rows(out["photo_retouch"])["portrait"]
    assert row["faces"] == 1 and 0.6 <= row["texture_kept"] < 0.98  # something was evened, most texture kept
    assert {s["step"] for s in out["photo_retouch"]["manual_steps"]} >= {"Blemishes", "Eyes and hair"}
    # Asked for far too much, the agent lowers the strength until the texture is kept.
    from app.agents import photo_agents

    def harsh(rgb, regions, strength):  # a smoothing that puts no detail back
        mask = np.zeros(rgb.shape[:2], np.float32)
        for box in regions:
            mask = np.maximum(mask, rc.ellipse_mask(rgb.shape[:2], box))
        return rgb * (1 - mask[..., None] * strength) + cv2.GaussianBlur(rgb, (0, 0), 3) * mask[..., None] * strength

    monkeypatch.setitem(photo_agents.RETOUCH_STRENGTH, "natural", 1.0)
    monkeypatch.setattr(photo_agents.rc, "smooth_skin", harsh)
    _, out = _pipeline(shoot, only=["portrait"])
    row = _rows(out["photo_retouch"])["portrait"]
    assert row["strength"] < 1.0 and row["texture_kept"] >= 0.6  # lowered until the texture is kept
    monkeypatch.undo()
    monkeypatch.setattr(analysis, "faces", lambda rgb: [dict(FACE)])
    # QC catches an over-smoothed face.
    base = analysis.load_rgb(shoot["photos"]["portrait"])
    plastic = rc.smooth_skin(base, [FACE], 1.0)
    plastic = cv2.GaussianBlur(plastic, (0, 0), 4)
    assert qc.texture_kept(base, plastic, [FACE]) < qc.TEXTURE_KEPT_MIN
    # Off when you say so.
    _, out = _pipeline(shoot, {shoot["sha"]["portrait"]: {"retouch": "off"}}, only=["portrait"])
    assert out["photo_retouch"]["photos"] == []


# ─── Agent 16 ───────────────────────────────────────────────────────────────


def test_background_is_replaced_with_separate_layers(shoot, faces_known):
    sha = shoot["sha"]["portrait"]
    _, out = _pipeline(shoot, {sha: {"background": "colour:#2040ff"}}, only=["portrait"])
    row = _rows(out["photo_composite"])["portrait"]
    assert row["done"] and os.path.isfile(row["layers"]["matte"])
    matte = Image.open(row["layers"]["matte"])
    assert matte.mode == "RGBA"  # the cut-out is its own layer, not burnt into the photo
    assert os.path.isfile(row["fusion_comp"])
    with open(row["fusion_comp"], encoding="utf-8") as fh:
        assert row["layers"]["matte"] in fusion.referenced_files(fh.read())
    assert qc.layers_check(row["fusion_comp"])["ok"] and row["matte_check"]["ok"]
    picture = np.asarray(Image.open(row["preview"]).convert("RGB"), dtype=np.float32) / 255
    corner = picture[:40, :40].reshape(-1, 3).mean(axis=0)
    face = picture[int(0.35 * picture.shape[0]), int(0.5 * picture.shape[1])]
    assert np.allclose(corner, [0x20 / 255, 0x40 / 255, 1.0], atol=0.08)  # the background is the new colour
    assert face[0] > face[2]  # the face is still the face
    # Removed: a PNG with transparency.
    _, out = _pipeline(shoot, {sha: {"background": "remove"}}, only=["portrait"])
    cut = Image.open(_rows(out["photo_composite"])["portrait"]["preview"])
    alpha = np.asarray(cut)[..., 3]
    assert cut.mode == "RGBA" and alpha[:40, :40].mean() < 20 and alpha[int(0.35 * alpha.shape[0]), alpha.shape[1] // 2] > 230
    _originals_unchanged(shoot)


def test_marked_areas_are_filled(shoot):
    sha = shoot["sha"]["object"]
    box = {"x": 70 / 1200, "y": 70 / 900, "w": 180 / 1200, "h": 180 / 900}
    _, out = _pipeline(shoot, {sha: {"remove_objects": [box]}}, only=["object"])
    picture = np.asarray(Image.open(_rows(out["photo_composite"])["object"]["preview"]).convert("RGB"), dtype=np.float32)
    area = picture[110:210, 110:210].reshape(-1, 3).mean(axis=0)
    assert area[0] - area[1] < 60  # the red sign is gone (it was 255 against 0)
    assert any(s["step"] == "Object removal in Resolve" for s in out["photo_composite"]["manual_steps"])


# ─── Agent 17 and the export ────────────────────────────────────────────────


def _export(shoot, data, out, settings=None):
    choices = dict(data["photo_choices"])
    if settings:
        choices[ALL] = {**choices.get(ALL, {}), "export": settings}
    return runner.export({**data, **out, "photo_choices": choices}, LocalPhotoEngine())


def test_designs_are_the_right_size_with_readable_text(shoot, faces_known):
    choices = {ALL: {"formats": ["instagram_square", "story", "poster_a4"], "text": "Spring collection"}}
    data, out = _pipeline(shoot, choices, only=["portrait"])
    row = _rows(out["photo_design"])["portrait"]
    assert [d["format"] for d in row["designs"]] == ["instagram_square", "story", "poster_a4"]
    assert all(os.path.isfile(p) for p in row["design_previews"])
    assert all(d["contrast"] >= 4.5 for d in row["designs"])
    exported = _export(shoot, data, out)
    designs = {f["format_name"]: f for f in exported["files"] if f["kind"] == "design"}
    for name, size in {"instagram_square": (1080, 1080), "story": (1080, 1920), "poster_a4": (2480, 3508)}.items():
        assert Image.open(designs[name]["path"]).size == size
        assert designs[name]["inside_safe_area"] is True
    # The face is in every crop.
    for d in row["designs"]:
        x0, y0, x1, y1 = d["crop_box"]
        assert x0 <= FACE["x"] and FACE["x"] + FACE["w"] <= x1 and y0 <= FACE["y"] + FACE["h"] / 2 <= y1


def test_exports_carry_an_srgb_profile(shoot):
    data, out = _pipeline(shoot, only=["good", "dark"])
    exported = _export(shoot, data, out)
    assert exported["export_dir"].startswith(os.path.join(shoot["folder_paths"]["09_Exports"], "photos"))
    for f in exported["files"]:
        with Image.open(f["path"]) as img:
            profile = ImageCms.ImageCmsProfile(io.BytesIO(img.info["icc_profile"]))
            assert "sRGB" in ImageCms.getProfileDescription(profile)
            exif = img.getexif()
            assert exif.get(0x0110) == "TestCam" and exif.get(0x0112, 1) == 1  # camera kept, upright
    sixteen = _export(shoot, data, out, {"format": "png", "bit_depth": 16})
    facts = qc.file_facts(sixteen["files"][0]["path"])
    assert (facts["format"], facts["bit_depth"]) == ("png", 16)
    _originals_unchanged(shoot)


# ─── Agent 18 ───────────────────────────────────────────────────────────────


def test_qc_compare_is_not_fooled_by_a_one_pixel_size_difference():
    """Found on the owner's photos: a preview 577 px wide against an export 578 px wide (rounding). Resampling the
    export by 0.998 blurred it, and a good export read 40 % softer than the approved preview."""
    big = _scene(1, w=3008, h=4000)  # a portrait photo, as the camera saved it
    reference = cv2.resize(big, (577, 768), interpolation=cv2.INTER_AREA)  # (width, height)
    result = cv2.resize(big, (578, 768), interpolation=cv2.INTER_AREA)
    cmp = qc.compare(reference, result)
    assert 0.9 <= cmp["sharpness_ratio"] <= 1.1, cmp
    assert abs(cmp["noise_change"]) < 0.3 and cmp["delta_e_mean"] < 1.0, cmp
    # And a really softer export is still caught.
    soft = qc.compare(reference, cv2.GaussianBlur(result, (0, 0), 1.5))
    assert soft["sharpness_ratio"] < qc.SHARPNESS_RATIO_MIN, soft


def test_qc_catches_a_wrong_export(shoot):
    data, out = _pipeline(shoot, only=["good", "cast", "noisy"])
    out["photo_export"] = _export(shoot, data, out)
    report = _run(A18PhotoQC(), {**data, **out})
    assert report["counts"]["fail"] == 0 and report["qc_status"] in ("PASS", "WARN")
    assert all(o["unchanged"] for o in report["originals"]) and len(report["originals"]) == 3
    assert os.path.isfile(report["report"]) and report["report"].startswith(shoot["folder_paths"]["13_Reports"])
    rows = {r["file"]: r for r in report["photos"]}
    assert rows["d_cast.jpg"]["verdict"] == "pass"
    assert rows["d_cast.jpg"]["checks"]["matches_approved"]["delta_e_mean"] <= qc.DELTA_E_PASS
    # Spoil the exports: one too dark and soft, one not a picture at all.
    cast_path = next(f["path"] for f in out["photo_export"]["files"] if f["path"].endswith("d_cast.jpg"))
    spoilt = cv2.GaussianBlur(analysis.load_rgb(cast_path, None) * 0.6, (0, 0), 3)
    Image.fromarray((spoilt * 255).astype(np.uint8)).save(cast_path, quality=90)
    good_path = next(f["path"] for f in out["photo_export"]["files"] if f["path"].endswith("a_good.jpg"))
    with open(good_path, "wb") as fh:
        fh.write(b"not a picture")
    report = _run(A18PhotoQC(), {**data, **out})
    rows = {r["file"]: r for r in report["photos"]}
    assert rows["a_good.jpg"]["verdict"] == "fail" and report["qc_status"] == "FAIL"
    cast = rows["d_cast.jpg"]
    assert cast["verdict"] == "check"
    assert cast["checks"]["matches_approved"]["ok"] is False and cast["checks"]["matches_approved"]["delta_e_mean"] > 6
    assert cast["checks"]["icc"]["ok"] is False  # the spoilt file was saved without a profile
    # A changed original fails everything that came from it.
    with open(shoot["photos"]["noisy"], "ab") as fh:
        fh.write(b"\0")
    report = _run(A18PhotoQC(), {**data, **out})
    rows = {r["file"]: r for r in report["photos"]}
    assert rows["f_noisy.jpg"]["checks"]["original_changed"] is True and rows["f_noisy.jpg"]["verdict"] == "fail"


# ─── The whole flow through the API ─────────────────────────────────────────


def _photo_project(db, shoot, owner_id, mode="HYBRID"):
    project = machine.create_project(db, name="Spring Shoot", slug="phase10-photos", project_type="photo",
                                     owner_id=owner_id, brief={"topic": "a spring collection"}, operating_mode=mode)
    project.root_path = str(shoot["root"])
    project.folder_paths = shoot["folder_paths"]
    evidence = shoot["root"] / "12_License_Evidence" / "own_photos.txt"
    evidence.write_text("Licence evidence: the owner's own photos")
    for key in ("good", "cast", "portrait", "blurred"):
        path = shoot["photos"][key]
        db.add(ProjectAsset(project_id=project.id, folder="04_Images", file_path=path, sha256=_sha(path),
                            size=os.path.getsize(path), mime="image/jpeg", rights_state="PENDING",
                            evidence_pointer=str(evidence),
                            metadata_json={"license_type": "owner-owned", "commercial_use": True}))
    db.commit()
    machine.advance(db, project.id)
    return project


def _waiting_gate(db, project_id):
    for _ in range(60):
        if run_worker_once(db, worker_id="phase10"):
            continue
        db.expire_all()
        waiting = [t for t in db.query(Task).filter(Task.project_id == project_id) if machine.is_awaiting_decision(db, t)]
        return WorkflowStage(waiting[0].stage) if waiting else None
    raise AssertionError("the workers never stopped")


@pytest.mark.integration
def test_photo_flow_revision_reject_approve_and_download_locked(db, shoot, client, owner_token, editor_token,
                                                                viewer_token):
    token, owner_id = owner_token
    owner, editor, viewer = ({"Authorization": f"Bearer {t}"} for t in (token, editor_token[0], viewer_token[0]))
    project = _photo_project(db, shoot, owner_id)
    base = f"/projects/{project.id}/photos"

    assert _waiting_gate(db, project.id) == WorkflowStage.PHOTO_PLAN_APPROVAL
    page = client.get(base, headers=viewer).json()
    assert len(page["photos"]) == 4 and page["gates"]["plan"]["waiting"] is True
    assert {p["file"]: p["verdict"] for p in page["photos"]}["b_blurred.jpg"] == "reject"
    assert page["you"] == {"role": "viewer", "can_change": False, "can_decide": False}
    preview = page["photos"][0]["previews"][0]["url"]
    assert client.get(preview, headers=viewer).status_code == 200
    src = page["photos"][0]["previews"][0]["src"]  # a signed link an <img> tag can show, no login token
    assert src.startswith("/media/preview?") and client.get(src).status_code == 200
    assert client.get(f"{base}/file", params={"path": shoot["photos"]["good"]}, headers=owner).status_code == 404

    # Choices: editors and the owner, not viewers. Invalid ones are refused with the reason.
    cast = shoot["sha"]["cast"]
    assert client.put(f"{base}/choices", json={"photo": cast, "changes": {"look": "warm"}}, headers=viewer).status_code == 403
    bad = client.put(f"{base}/choices", json={"photo": cast, "changes": {"crop": "wide"}}, headers=editor)
    assert bad.status_code == 422 and "ratio" in bad.json()["detail"]
    assert client.put(f"{base}/choices", json={"photo": cast, "changes": {"color": "neutral", "crop": "4:5"}},
                      headers=editor).status_code == 200
    assert client.put(f"{base}/choices", json={"changes": {"formats": ["instagram_square"], "text": "Spring"}},
                      headers=editor).status_code == 200

    # A revision of the plan: only the owner, with words, and the intake runs again.
    revision = {"gate": "plan", "comment": "Keep the blurred one out, take the new choices"}
    assert client.post(f"{base}/revision", json=revision, headers=editor).status_code == 403
    assert client.post(f"{base}/revision", json={**revision, "redo": "design"}, headers=owner).status_code == 422
    assert client.post(f"{base}/revision", json=revision, headers=owner).status_code == 200
    assert _waiting_gate(db, project.id) == WorkflowStage.PHOTO_PLAN_APPROVAL
    assert client.post(f"{base}/decision", json={"gate": "plan", "decision": "APPROVE"}, headers=editor).status_code == 403
    assert client.post(f"{base}/decision", json={"gate": "plan", "decision": "APPROVE"}, headers=owner).status_code == 200

    assert _waiting_gate(db, project.id) == WorkflowStage.PHOTO_EDIT_APPROVAL
    page = client.get(base, headers=owner).json()
    cast_row = next(p for p in page["photos"] if p["photo"] == cast)
    assert [p["step"] for p in cast_row["previews"]][:2] == ["original", "colour"]
    assert cast_row["choices"] == {"color": "neutral", "crop": "4:5"}
    assert cast_row["designs"][0]["format"] == "instagram_square"
    colour_preview = next(p for p in cast_row["previews"] if p["step"] == "colour")
    w, h = Image.open(io.BytesIO(client.get(colour_preview["url"], headers=owner).content)).size
    assert abs(w / h - 4 / 5) < 0.01  # your crop

    assert client.post(f"{base}/decision", json={"gate": "edit", "decision": "APPROVE"}, headers=owner).status_code == 200
    assert _waiting_gate(db, project.id) == WorkflowStage.PHOTO_FINAL_APPROVAL
    page = client.get(base, headers=viewer).json()
    assert page["qc"]["counts"]["fail"] == 0 and all(o["unchanged"] for o in page["qc"]["originals"])
    assert page["export"]["files"] and all(f["url"] is None and f["src"] is None
                                           for f in page["export"]["files"])  # viewers: locked
    owner_page = client.get(base, headers=owner).json()
    export_url = owner_page["export"]["files"][0]["url"]
    assert client.get(export_url, headers=owner).status_code == 200
    assert client.get(export_url, headers=viewer).status_code == 409
    for headers in (viewer, owner):
        assert client.get(f"{base}/download", headers=headers).status_code == 409
    assert page["delivery"]["allowed"] is False

    # Reject: a reason is needed, and everything stays locked.
    assert client.post(f"{base}/decision", json={"gate": "final", "decision": "REJECT"}, headers=owner).status_code == 422
    assert client.post(f"{base}/decision", json={"gate": "final", "decision": "REJECT", "comment": "not this one"},
                       headers=owner).status_code == 200
    assert client.get(f"{base}/download", headers=owner).status_code == 409
    # The owner asks for the export again; then approves (test database only).
    assert client.post(f"/projects/{project.id}/restart", json={"stage": int(WorkflowStage.PHOTO_EXPORT),
                                                                "reason": "after the rejection"},
                       headers=owner).status_code == 200
    assert _waiting_gate(db, project.id) == WorkflowStage.PHOTO_FINAL_APPROVAL
    assert client.post(f"{base}/decision", json={"gate": "final", "decision": "APPROVE"}, headers=owner).status_code == 200
    assert _waiting_gate(db, project.id) is None
    db.expire_all()
    delivery = (db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.PHOTO_DELIVERY))
                .order_by(Task.created_at.desc()).first())
    assert delivery.status in (TaskStatus.SUCCEEDED, TaskStatus.APPROVED), delivery.last_error
    response = client.get(f"{base}/download", headers=viewer)
    assert response.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert "delivery_manifest.json" in names and any(n.startswith("designs/") for n in names)
    assert "b_blurred.jpg" not in names  # rejected by the measurements, never exported
    assert client.get(base, headers=viewer).json()["export"]["files"][0]["url"]  # unlocked for everyone now
    _originals_unchanged(shoot)


@pytest.mark.integration
def test_auto_mode_never_gives_the_final_photo_approval(db, shoot, owner_token):
    _, owner_id = owner_token
    project = _photo_project(db, shoot, owner_id, mode="AUTO")
    # Plan and edit approve themselves in AUTO when nothing needs a look; the final approval always waits for you.
    assert _waiting_gate(db, project.id) == WorkflowStage.PHOTO_FINAL_APPROVAL
    db.expire_all()
    gates = {t.stage: t.status for t in db.query(Task).filter(Task.project_id == project.id)
             if t.stage in (int(WorkflowStage.PHOTO_PLAN_APPROVAL), int(WorkflowStage.PHOTO_EDIT_APPROVAL),
                            int(WorkflowStage.PHOTO_FINAL_APPROVAL))}
    assert gates[int(WorkflowStage.PHOTO_PLAN_APPROVAL)] == TaskStatus.APPROVED
    assert gates[int(WorkflowStage.PHOTO_EDIT_APPROVAL)] == TaskStatus.APPROVED
    assert gates[int(WorkflowStage.PHOTO_FINAL_APPROVAL)] != TaskStatus.APPROVED
    assert db.query(Task).filter(Task.project_id == project.id,
                                 Task.stage == int(WorkflowStage.PHOTO_DELIVERY)).first() is None
