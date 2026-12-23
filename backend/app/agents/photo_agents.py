"""The photo agents (Phase 10): 13 intake and plan, 15 colour, 14 retouching, 16 compositing, 17 design, 18 QC.

Each agent adds its part to every photo's edit recipe (app/photo/recipe.py) and has the photo engine make a preview,
so you approve what you see. Your choices (app/photo/choices.py) win over the agents' proposals. Nothing touches an
original; everything made goes to 07_Resolve_Project/photo, 08_Proxy_Media/photo, 09_Exports/photos or 13_Reports.
"""
from __future__ import annotations

import copy
import json
import os
import re
import statistics
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

from app.agents.base import BaseAgent
from app.photo import analysis, design, fusion, qc
from app.photo import recipe as rc
from app.photo.choices import ALL, for_photo
from app.photo.engine import LocalPhotoEngine, PhotoEngineError

PHOTO_FOLDERS = ("04_Images", "02_Raw_Footage")
RETOUCH_STRENGTH = {"off": 0.0, "light": 0.2, "natural": 0.35}
WB_AMOUNT = {"as_shot": 0.0, "balanced": 0.5, "neutral": 1.0}
# Warm light early or late in the day (golden hour) is kept as shot by "balanced", the default. The hours are the
# camera's local clock, roughly the sun's last and first hours anywhere; the sun's real position needs the place.
GOLDEN_HOURS = set(range(5, 9)) | set(range(15, 19))  # 05:00-08:59 and 15:00-18:59
WARM_LIGHT_MAX_BLUE = 40.0  # blue more than 40 % under green is more likely lamp light or a wrong camera setting


def _hour_taken(meta: Dict[str, Any]) -> Optional[int]:
    """The hour from the photo's own "taken" time (EXIF "2026:10:20 16:10:18"), or None when the file has none."""
    match = re.match(r"\d{4}:\d{2}:\d{2} (\d{2}):", str(meta.get("taken") or ""))
    return int(match.group(1)) if match else None


def is_golden_hour_light(blue_pct: float, red_pct: float, hour: Optional[int]) -> bool:
    """Warm light that is part of the picture: warm (blue under green, red not), moderate, and taken early or late."""
    return hour in GOLDEN_HOURS and -WARM_LIGHT_MAX_BLUE <= blue_pct < 0 and red_pct > blue_pct
DEFAULT_EXPORT = {"format": "jpeg", "bit_depth": 8, "long_side": None, "quality": 92, "metadata": True}


# ─── Shared helpers ─────────────────────────────────────────────────────────


def _version(input_data: Dict[str, Any]) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", input_data.get("input_version") or "initial")


def folder(input_data: Dict[str, Any], name: str, *parts: str) -> str:
    """A writable project folder (or, for a test without a project folder, the system temp folder)."""
    base = (input_data.get("folder_paths") or {}).get(name)
    if not base:
        base = os.path.join(tempfile.gettempdir(), "davance_photo", str(input_data.get("project_id") or "test"), name)
    path = os.path.join(base, *parts)
    os.makedirs(path, exist_ok=True)
    return path


def photos_in(input_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for item in input_data.get("files") or []:
        path = item.get("file_path") or ""
        if item.get("folder") in PHOTO_FOLDERS and analysis.is_photo(path) and not item.get("is_proxy"):
            out.append({"sha256": item.get("sha256") or "", "path": path, "file": os.path.basename(path),
                        "raw": analysis.is_raw(path), "asset_id": item.get("id")})
    return sorted(out, key=lambda p: p["file"].lower())


def engine_of(input_data: Dict[str, Any]):
    return input_data.get("_photo_engine") or LocalPhotoEngine()


def choices_of(input_data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return input_data.get("photo_choices") or {}


def recipes_from(input_data: Dict[str, Any], *keys: str) -> List[Dict[str, Any]]:
    """The newest recipes: from the first of `keys` (an upstream photo step's output) that has them."""
    for key in keys:
        data = input_data.get(key) or {}
        if data.get("recipes"):
            return copy.deepcopy(data["recipes"])
    raise ValueError("no edit recipes from the earlier photo steps")


def kept(recipes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for r in recipes if r.get("kept", True)]


def measurements(input_data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {row["photo"]: row for row in (input_data.get("photo_intake") or {}).get("photos", [])}


def preview(engine, recipe: Dict[str, Any], out_dir: str, version: str, name: str) -> Dict[str, Any]:
    """The photo as the recipe makes it. In Resolve the recipe is applied first, as version davance-<version>."""
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(recipe["file"])[0])
    try:
        if engine.is_resolve and name != "original":
            engine.apply([recipe], recipe.get("album") or "photos", f"{version}-{name}")
        return engine.preview(recipe, os.path.join(out_dir, f"{stem}_{name}"))
    except PhotoEngineError as exc:
        return {"path": None, "why": str(exc)}


def boxes_in_crop(boxes: List[Dict[str, float]], crop: Optional[List[float]]) -> List[Dict[str, float]]:
    """Face boxes (fractions of the whole photo) in the coordinates of the cropped photo; boxes cut off are dropped."""
    if not crop:
        return boxes
    x0, y0, x1, y1 = crop
    cw, ch = x1 - x0, y1 - y0
    out = []
    for b in boxes:
        nx, ny = (b["x"] - x0) / cw, (b["y"] - y0) / ch
        nb = {"x": nx, "y": ny, "w": b["w"] / cw, "h": b["h"] / ch}
        if nx >= 0 and ny >= 0 and nx + nb["w"] <= 1 and ny + nb["h"] <= 1:
            out.append(nb)
    return out


class _PhotoAgent(BaseAgent):
    def output(self, input_data: Dict[str, Any], summary: str, photos: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
        engine = engine_of(input_data)
        notes = list(extra.pop("notes", []))
        if not engine.is_resolve:
            notes.append(f"Made by the {engine.note}.")
        return {"agent_id": self.AGENT_ID, "summary": summary, "engine": engine.name, "photos": photos, "notes": notes,
                "manual_steps": extra.pop("manual_steps", []), "warnings": extra.pop("warnings", []),
                "version": input_data.get("input_version") or "initial", **extra}


# ─── Agent 13: intake, metadata, measurements and the plan ─────────────────


class A13PhotoIntake(_PhotoAgent):
    """Photo Intake, Image Metadata, Photo Analysis, Editing Plan and Photo Project Management."""

    AGENT_ID = "A13"

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        photos = photos_in(input_data)
        if not photos:
            raise ValueError("there are no photos in 04_Images")
        engine = engine_of(input_data)
        choices = choices_of(input_data)
        album = f"{(input_data.get('brief') or {}).get('slug') or 'photos'}"
        prepared = engine.prepare(photos, album)
        prev_dir = folder(input_data, "08_Proxy_Media", "photo", _version(input_data), "original")
        rows: List[Dict[str, Any]] = []
        recipes: List[Dict[str, Any]] = []
        warnings: List[str] = []
        for p in photos:
            fingerprint = analysis.sha256_of(p["path"])
            meta = analysis.read_metadata(p["path"])
            recipe = rc.new_recipe(p)
            recipe["photo"] = fingerprint
            recipe["album"] = album
            shown = preview(engine, recipe, prev_dir, _version(input_data), "original")
            m: Optional[Dict[str, Any]] = None
            why_not = None
            source = p["path"] if not p["raw"] else shown.get("path")
            if source and os.path.isfile(source):
                m = analysis.measure_file(source)
            else:
                why_not = shown.get("why") or "no picture to measure"
            verdict, problems, needs = analysis.findings(m) if m else ("check", [f"not measured: {why_not}"], [])
            mine = for_photo(choices, fingerprint)
            if mine.get("keep") == "leave_out":
                verdict, keep_reason = "left_out", "you left it out"
            elif mine.get("keep") == "keep":
                keep_reason = "you kept it"
            else:
                keep_reason = None
            if p["sha256"] and p["sha256"] != fingerprint:
                warnings.append(f"{p['file']}: the file's fingerprint differs from the one taken when it was added")
            recipe["kept"] = verdict not in {"reject", "left_out"} or mine.get("keep") == "keep"
            recipes.append(recipe)
            rows.append({"photo": fingerprint, "file": p["file"], "raw": p["raw"], "metadata": meta,
                         "measurements": m, "verdict": verdict, "problems": problems, "needs": needs,
                         "kept": recipe["kept"], "keep_reason": keep_reason, "preview": shown.get("path"),
                         "fingerprint": fingerprint})
        # Near-duplicates: the sharper one is kept, the other is marked for you to check.
        measured = [r for r in rows if r["measurements"]]
        for i, a in enumerate(measured):
            for b in measured[i + 1:]:
                if analysis.hash_distance(a["measurements"]["dhash"], b["measurements"]["dhash"]) <= analysis.DUPLICATE_DISTANCE:
                    weaker = min((a, b), key=lambda r: r["measurements"]["sharpness"]["sharpest_part"])
                    other = b if weaker is a else a
                    if "duplicate_of" in weaker:
                        continue  # already marked against the first, sharper match
                    weaker["duplicate_of"] = other["file"]
                    weaker["problems"].append(f"nearly the same picture as {other['file']}, which is sharper")
                    if weaker["verdict"] == "keep":
                        weaker["verdict"] = "check"
        series = {}
        for r in rows:
            camera = (r["metadata"] or {}).get("camera") or "unknown camera"
            series.setdefault(camera, []).append(r["file"])
        counts = {v: sum(1 for r in rows if r["verdict"] == v) for v in ("keep", "check", "reject", "left_out")}
        faces_measured = any(r["measurements"] and r["measurements"]["faces"] is not None for r in rows)
        notes = [f"{len(rows)} photo(s) from {len(series)} camera(s): " +
                 "; ".join(f"{cam} ({len(files)})" for cam, files in series.items())]
        if not faces_measured:
            notes.append("Faces were not measured: the face model is not installed. Mark portraits yourself (Photos page) "
                         "to have them retouched.")
        raw = [r["file"] for r in rows if r["raw"]]
        if raw and not engine.is_resolve:
            notes.append(f"{len(raw)} RAW photo(s) need Resolve to be developed and measured: {', '.join(raw[:5])}")
        summary = (f"{len(rows)} photo(s) taken in and measured: {counts['keep']} to keep, {counts['check']} to check, "
                   f"{counts['reject']} rejected" + (f", {counts['left_out']} left out by you" if counts["left_out"] else "") + ".")
        return self.output(input_data, summary, rows, recipes=recipes, album=prepared, series=series, counts=counts,
                           fingerprints={r["photo"]: r["fingerprint"] for r in rows}, notes=notes, warnings=warnings,
                           schedule=["your plan approval", "colour", "retouching", "compositing", "design",
                                     "your edit approval", "export", "QC", "your final approval", "delivery"])


# ─── Agent 15: RAW development, exposure, white balance, colour and looks ──


class A15PhotoColor(_PhotoAgent):
    AGENT_ID = "A15"

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        engine = engine_of(input_data)
        choices = choices_of(input_data)
        recipes = recipes_from(input_data, "photo_intake")
        meas = measurements(input_data)
        prev_dir = folder(input_data, "08_Proxy_Media", "photo", _version(input_data), "color")
        # Photos of one series (same camera, same hour) get the same white balance, so they match side by side.
        groups: Dict[str, List[str]] = {}
        for r in kept(recipes):
            row = meas.get(r["photo"]) or {}
            meta = row.get("metadata") or {}
            groups.setdefault(f"{meta.get('camera')}|{(meta.get('taken') or '')[:13]}", []).append(r["photo"])
        group_gains: Dict[str, List[float]] = {}
        group_golden: Dict[str, bool] = {}  # one decision per series, so photos side by side still match
        for key, members in groups.items():
            wbs = [meas[m]["measurements"]["white_balance"] for m in members
                   if (meas.get(m) or {}).get("measurements")]
            if wbs:
                gains = [wb["neutral_gains"] for wb in wbs]
                group_gains[key] = [round(statistics.median(g[i] for g in gains), 4) for i in range(3)]
                meta = (meas.get(members[0]) or {}).get("metadata") or {}
                group_golden[key] = is_golden_hour_light(statistics.median(wb["cast_blue_pct"] for wb in wbs),
                                                         statistics.median(wb["cast_red_pct"] for wb in wbs),
                                                         _hour_taken(meta))
        rows, manual = [], []
        for r in recipes:
            if not r.get("kept", True):
                continue
            row = meas.get(r["photo"]) or {}
            m = row.get("measurements")
            mine = for_photo(choices, r["photo"])
            reasons = []
            cdl = rc.identity_cdl()
            if m:
                stops = float(mine["exposure"]) if "exposure" in mine else m["exposure"]["suggested_stops"]
                if stops:
                    cdl = rc.combine_cdl(cdl, slope=[rc.stops_to_slope(stops)] * 3)
                    reasons.append(f"exposure {stops:+.2f} stops ({'your choice' if 'exposure' in mine else 'measured'})")
                colour = mine.get("color", "balanced")
                cast = m["white_balance"]["cast"]
                meta = row.get("metadata") or {}
                key = f"{meta.get('camera')}|{(meta.get('taken') or '')[:13]}"
                golden = colour == "balanced" and cast != "neutral" and group_golden.get(key, False)
                amount = WB_AMOUNT[colour] if (colour != "balanced" or cast != "neutral") and not golden else 0.0
                if golden:
                    reasons.append(f"warm light kept as shot: taken at {_hour_taken(meta):02d}h, early or late in the "
                                   "day (golden hour). Choose colour 'neutral' to correct it")
                if amount:
                    gains = group_gains.get(key, m["white_balance"]["neutral_gains"])
                    cdl = rc.combine_cdl(cdl, slope=rc.gains_to_slope(gains, amount))
                    reasons.append(f"white balance: {int(amount * 100)} % of the way to neutral (a {cast} cast; "
                                   f"{'your choice' if 'color' in mine else 'balanced: half way, the default'})")
                elif colour == "as_shot":
                    reasons.append("colour kept as shot (your choice)")
                if m["noise_sigma"] > analysis.NOISY_SIGMA:
                    manual.append({"photo": r["photo"], "file": r["file"], "step": "Noise reduction",
                                   "how": "Resolve Photo page: add a node and use Noise Reduction (Resolve Studio); "
                                          f"measured noise sigma {m['noise_sigma']}"})
            elif r.get("raw"):
                reasons.append("RAW: developed by Resolve with the camera's own settings; measured once Resolve previews it")
            look = mine.get("look", "natural")
            if look != "natural":
                reasons.append(f"look: {look.replace('_', ' ')} (your choice)")
            crop = mine.get("crop")
            r["color"] = {"cdl": cdl, "look": look, "reasons": reasons}
            if crop and crop != "none":
                shape = tuple(reversed(m["size_measured"])) if m else (1000, 1000)
                faces = m.get("faces") if m else None
                r["transform"] = {**r["transform"], "crop_ratio": crop, "crop_box": rc.crop_box_for(shape, crop, faces)}
                reasons.append(f"cropped to {crop} (your choice)" + (" around the faces" if faces else ""))
            r.update(rc.with_stage(r, "A15"))
            shown = preview(engine, r, prev_dir, _version(input_data), "color")
            rows.append({"photo": r["photo"], "file": r["file"], "cdl": cdl, "look": look, "reasons": reasons,
                         "crop": r["transform"].get("crop_ratio"), "preview": shown.get("path"),
                         "preview_problem": shown.get("why")})
        icc = ("Exports are for screens: sRGB. The local engine embeds an sRGB profile in 8-bit files; Resolve's export "
               "has no profile setting, so Agent 18 checks each exported file for one.")
        changed = sum(1 for r in rows if r["cdl"] != rc.identity_cdl() or r["look"] != "natural" or r["crop"])
        golden = sum(1 for r in rows if any(w.startswith("warm light kept as shot") for w in r["reasons"]))
        summary = (f"Colour set for {len(rows)} photo(s); {changed} changed, the rest kept as shot"
                   + (f" ({golden} for their golden-hour light)." if golden else "."))
        return self.output(input_data, summary, rows, recipes=recipes, output_profile="sRGB", icc=icc,
                           series={k: len(v) for k, v in groups.items()}, manual_steps=manual)


# ─── Agent 14: natural portrait retouching ─────────────────────────────────


class A14PhotoRetouch(_PhotoAgent):
    AGENT_ID = "A14"

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        engine = engine_of(input_data)
        choices = choices_of(input_data)
        recipes = recipes_from(input_data, "photo_color")
        meas = measurements(input_data)
        prev_dir = folder(input_data, "08_Proxy_Media", "photo", _version(input_data), "retouch")
        rows, manual = [], []
        for r in recipes:
            if not r.get("kept", True):
                continue
            m = (meas.get(r["photo"]) or {}).get("measurements") or {}
            mine = for_photo(choices, r["photo"])
            faces = m.get("faces")
            portrait = bool(faces) or bool(mine.get("portrait"))
            level = mine.get("retouch", "natural")
            if not portrait or level == "off":
                r["retouch"] = {**r["retouch"], "enabled": False,
                                "reasons": ["you switched retouching off"] if level == "off" else ["no face in this photo"]}
                continue
            strength = RETOUCH_STRENGTH[level]
            regions = faces or []
            check = None
            if regions and not r.get("raw"):
                # Self-check: keep at least 60 % of the fine texture in the faces, lowering the strength if needed.
                before = analysis.load_rgb(r["source_path"], 1024)
                base = rc.apply_cdl(before, r["color"]["cdl"])
                while True:
                    after = rc.smooth_skin(base, regions, strength)
                    check = qc.texture_kept(base, after, regions)
                    if check is None or check >= qc.TEXTURE_KEPT_MIN or strength <= 0.1:
                        break
                    strength = round(strength - 0.05, 2)
            reasons = [f"{level} retouching at strength {strength}" + (f"; {round(check * 100)} % of the skin texture kept"
                                                                         if check is not None else "")]
            if not regions:
                reasons.append("no face boxes (face model not installed): Resolve's Face Refinement finds the face itself; "
                               "the local engine does nothing here")
            r["retouch"] = {"enabled": True, "regions": regions, "strength": strength, "texture_kept": check,
                            "reasons": reasons, "manual_steps": []}
            steps = [
                ("Blemishes", "Resolve: Patch Replacer on a node, one spot at a time (positions cannot be set by script)"),
                ("Eyes and hair", "Resolve: a power window on the eyes for a little contrast; stray hairs with Patch Replacer"),
                ("Portrait lighting", "Resolve Studio: Relight, or a soft power window lifting the face by up to a third of a stop"),
            ]
            for step, how in steps:
                manual.append({"photo": r["photo"], "file": r["file"], "step": step, "how": how})
            r.update(rc.with_stage(r, "A14"))
            shown = preview(engine, r, prev_dir, _version(input_data), "retouch")
            rows.append({"photo": r["photo"], "file": r["file"], "strength": strength, "faces": len(regions),
                         "texture_kept": check, "reasons": reasons, "preview": shown.get("path")})
        summary = (f"Retouched {len(rows)} portrait(s), naturally: tones evened, texture kept."
                   if rows else "No portraits to retouch.")
        return self.output(input_data, summary, rows, recipes=recipes, manual_steps=manual)


# ─── Agent 16: masks, background and object work you asked for ─────────────


class A16PhotoComposite(_PhotoAgent):
    AGENT_ID = "A16"

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        engine = engine_of(input_data)
        choices = choices_of(input_data)
        recipes = recipes_from(input_data, "photo_retouch", "photo_color")
        meas = measurements(input_data)
        by_sha = {r["photo"]: r for r in recipes}
        comp_root = folder(input_data, "07_Resolve_Project", "photo", _version(input_data))
        prev_dir = folder(input_data, "08_Proxy_Media", "photo", _version(input_data), "composite")
        rows, manual = [], []
        for r in recipes:
            if not r.get("kept", True):
                continue
            mine = for_photo(choices, r["photo"])
            background, boxes = mine.get("background"), mine.get("remove_objects") or []
            if not background and not boxes:
                continue
            if r.get("raw") and not engine.is_resolve:
                rows.append({"photo": r["photo"], "file": r["file"], "done": False,
                             "why": "RAW: the local engine cannot develop it; Resolve does"})
                continue
            stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(r["file"])[0])
            layers: Dict[str, Any] = {}
            reasons = []
            comp = {**r["composite"], "remove_boxes": boxes, "background": None, "manual_steps": []}
            if boxes:
                reasons.append(f"{len(boxes)} area(s) filled from their surroundings (your choice)")
                manual.append({"photo": r["photo"], "file": r["file"], "step": "Object removal in Resolve",
                               "how": "Resolve: Patch Replacer over each marked area (positions cannot be set by script); "
                                      "the local engine fills them with OpenCV inpainting"})
            if background:
                faces = ((meas.get(r["photo"]) or {}).get("measurements") or {}).get("faces")
                matte = rc.subject_mask(analysis.load_rgb(r["source_path"], 1600), faces)
                matte_path = os.path.join(comp_root, f"{stem}_matte.png")
                alpha = Image.fromarray((matte * 255 + 0.5).astype(np.uint8), "L")
                layer = Image.new("RGBA", alpha.size, (255, 255, 255, 255))
                layer.putalpha(alpha)
                layer.save(matte_path)
                layers["matte"] = matte_path
                if background == "remove":
                    comp["background"] = "remove"
                    reasons.append("background removed: the photo is delivered as a PNG with transparency")
                elif background == "white" or background.startswith("colour:"):
                    colour = [1.0, 1.0, 1.0] if background == "white" else \
                        [int(background[8 + i:10 + i], 16) / 255 for i in (0, 2, 4)]
                    comp.update(background="colour" if background != "white" else "white", background_colour=colour)
                    layers["background_colour"] = colour
                    reasons.append(f"background replaced with {'white' if background == 'white' else background[7:]}")
                else:
                    other = by_sha.get(background.split(":", 1)[1])
                    if other is None:
                        reasons.append("the background photo is not in this project; background left as it is")
                    else:
                        comp.update(background="photo", background_file=other["source_path"])
                        layers["background"] = other["source_path"]
                        reasons.append(f"background replaced with {other['file']}")
                manual.append({"photo": r["photo"], "file": r["file"], "step": "Check the cut-out edge",
                               "how": "look at hair and fine edges in the preview; in Resolve, refine with Magic Mask "
                                      "(Resolve Studio) on the composition's matte"})
                comp["matte_check"] = qc.matte_check(matte_path)
            comp["layers"] = layers
            if layers:
                comp["fusion_comp"] = fusion.write(os.path.join(comp_root, f"{stem}_composite.comp"), layers)
            comp["reasons"] = reasons
            r["composite"] = comp
            r.update(rc.with_stage(r, "A16"))
            shown = preview(engine, r, prev_dir, _version(input_data), "composite")
            rows.append({"photo": r["photo"], "file": r["file"], "done": True, "reasons": reasons, "layers": layers,
                         "fusion_comp": comp.get("fusion_comp"), "matte_check": comp.get("matte_check"),
                         "preview": shown.get("path")})
        summary = (f"Compositing done on {len(rows)} photo(s), as you asked; every layer stays separate."
                   if rows else "No compositing asked for.")
        return self.output(input_data, summary, rows, recipes=recipes, manual_steps=manual,
                           notes=["Resolve saves no layered files: the layers are separate files joined by a Fusion "
                                  "composition, which Resolve loads onto the photo."] if rows else [])


# ─── Agent 17: the formats and designs you asked for ───────────────────────


class A17PhotoDesign(_PhotoAgent):
    AGENT_ID = "A17"

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        engine = engine_of(input_data)
        choices = choices_of(input_data)
        recipes = recipes_from(input_data, "photo_composite", "photo_retouch", "photo_color")
        meas = measurements(input_data)
        project = choices.get(ALL) or {}
        formats = project.get("formats") or []
        text = project.get("text") or ""
        prev_dir = folder(input_data, "08_Proxy_Media", "photo", _version(input_data), "final")
        rows = []
        for r in recipes:
            if not r.get("kept", True):
                continue
            m = (meas.get(r["photo"]) or {}).get("measurements") or {}
            shape = tuple(reversed(m["size_measured"])) if m.get("size_measured") else (1000, 1000)
            comp_dir = folder(input_data, "07_Resolve_Project", "photo", _version(input_data),
                              re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(r["file"])[0]))
            outputs = design.plan_outputs(r, shape, m.get("faces"), formats, text, comp_dir) if formats else []
            r["design"] = {"outputs": outputs}
            r.update(rc.with_stage(r, "A17"))
            shown = preview(engine, r, prev_dir, _version(input_data), "final")
            design_previews = []
            if outputs and not engine.is_resolve and not r.get("raw"):
                full, _ = engine._render({**r, "transform": {**r["transform"], "crop_box": None}}, 1600)
                design_previews = [f["path"] for f in design.render_outputs(r, full, prev_dir)]
            rows.append({"photo": r["photo"], "file": r["file"], "preview": shown.get("path"),
                         "preview_problem": shown.get("why"), "designs": [
                             {k: o.get(k) for k in ("format", "label", "size", "crop_box", "text", "contrast", "note",
                                                  "fusion_comp")}
                             for o in outputs], "design_previews": design_previews})
        notes = []
        if not formats:
            notes.append("No formats chosen, so no designs: each photo is delivered on its own.")
        elif engine.is_resolve:
            notes.append("In Resolve each design is a Fusion composition on the photo; exporting several designs of one "
                         "photo needs one version per design, which is a manual step for now.")
        summary = (f"{len(rows)} photo(s) ready for your approval" +
                   (f", each in {len(formats)} format(s)" if formats else "") + ".")
        return self.output(input_data, summary, rows, recipes=recipes, formats=formats, text=text or None, notes=notes)


# ─── Agent 18: checks on the exported files ────────────────────────────────


class A18PhotoQC(_PhotoAgent):
    AGENT_ID = "A18"

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        export = input_data.get("photo_export") or {}
        design_out = input_data.get("photo_design") or {}
        color_out = input_data.get("photo_color") or {}
        recipes = {r["photo"]: r for r in recipes_from(input_data, "photo_design", "photo_composite",
                                                       "photo_retouch", "photo_color")}
        approved = {row["photo"]: row.get("preview") for row in design_out.get("photos", [])}
        before_retouch = {row["photo"]: row.get("preview") for row in color_out.get("photos", [])}
        fingerprints = (input_data.get("photo_intake") or {}).get("fingerprints") or {}
        intake = measurements(input_data)
        settings = export.get("settings") or DEFAULT_EXPORT
        rows, failed = [], 0
        for f in export.get("files", []):
            r = recipes.get(f.get("photo")) or {}
            facts = qc.file_facts(f["path"])
            checks: Dict[str, Any] = {"file": facts}
            if f.get("kind") == "design":
                checks["size"] = {"ok": [facts.get("width"), facts.get("height")] == [f.get("width"), f.get("height")],
                                  "expected": [f.get("width"), f.get("height")]}
                if "inside_safe_area" in f:
                    checks["text"] = {"ok": bool(f["inside_safe_area"]), "why": None if f["inside_safe_area"] else
                                      "the text leaves the safe area"}
            else:
                want = "png" if f.get("transparent") and settings["format"] == "jpeg" else settings["format"]
                checks["format"] = {"ok": facts.get("format") == want and facts.get("bit_depth") == (
                    settings["bit_depth"] if want != "jpeg" else 8), "expected": f"{want}, {settings['bit_depth']}-bit"}
                if settings.get("long_side"):
                    checks["size"] = {"ok": max(facts.get("width") or 0, facts.get("height") or 0) == settings["long_side"],
                                      "expected_long_side": settings["long_side"]}
                checks["icc"] = {"ok": bool(facts.get("icc_profile")) or facts.get("bit_depth") == 16,
                                 "embedded": facts.get("icc_profile"),
                                 "why": None if facts.get("icc_profile") else "no colour profile embedded"}
                ref = approved.get(f.get("photo"))
                if facts.get("decodes") and ref and os.path.isfile(ref):
                    cmp = qc.compare(analysis.load_rgb(ref, qc.COMPARE_SIDE), analysis.load_rgb(f["path"], qc.COMPARE_SIDE))
                    cmp["ok"] = cmp["delta_e_mean"] <= qc.DELTA_E_PASS and (cmp["sharpness_ratio"] or 1) >= qc.SHARPNESS_RATIO_MIN \
                        and cmp["noise_change"] <= qc.NOISE_INCREASE_MAX
                    checks["matches_approved"] = cmp
                retouch = r.get("retouch") or {}
                pre = before_retouch.get(f.get("photo"))
                if retouch.get("enabled") and retouch.get("regions") and pre and os.path.isfile(pre) and facts.get("decodes"):
                    regions = boxes_in_crop(retouch["regions"], (r.get("transform") or {}).get("crop_box"))
                    kept_share = qc.texture_kept(analysis.load_rgb(pre, 1024), analysis.load_rgb(f["path"], 1024), regions)
                    checks["retouching"] = {"ok": kept_share is None or kept_share >= qc.TEXTURE_KEPT_MIN,
                                            "texture_kept": kept_share, "limit": qc.TEXTURE_KEPT_MIN}
                comp = r.get("composite") or {}
                if comp.get("layers", {}).get("matte"):
                    checks["matte"] = qc.matte_check(comp["layers"]["matte"])
                if comp.get("fusion_comp"):
                    checks["layers"] = qc.layers_check(comp["fusion_comp"])
                noise_before = ((intake.get(f.get("photo")) or {}).get("measurements") or {}).get("noise_sigma")
                if noise_before is not None:
                    checks["noise"] = {"before": noise_before}
            source = r.get("source_path")
            if source and fingerprints.get(f.get("photo")):
                now = analysis.sha256_of(source) if os.path.isfile(source) else None
                checks["original_changed"] = now != fingerprints[f["photo"]]
            result = qc.verdict(checks)
            failed += result == "fail"
            rows.append({"photo": f.get("photo"), "file": os.path.basename(f["path"]), "kind": f.get("kind", "photo"),
                         "format_name": f.get("format_name"), "verdict": result, "checks": checks})
        originals = [{"photo": sha, "unchanged": analysis.sha256_of(r["source_path"]) == sha}
                     for sha, r in recipes.items() if os.path.isfile(r.get("source_path") or "")]
        counts = {v: sum(1 for r in rows if r["verdict"] == v) for v in ("pass", "check", "fail")}
        reports = folder(input_data, "13_Reports")
        name = f"photo_qc_{_version(input_data)}"
        with open(os.path.join(reports, name + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"counts": counts, "files": rows, "originals": originals}, fh, indent=1, default=str)
        lines = [f"# Photo QC ({_version(input_data)})", "", f"{counts['pass']} pass, {counts['check']} to check, "
                 f"{counts['fail']} fail. Originals unchanged: {sum(o['unchanged'] for o in originals)}/{len(originals)}.", ""]
        for row in rows:
            lines.append(f"- {row['file']}: {row['verdict']}")
        with open(os.path.join(reports, name + ".md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        skipped = export.get("skipped") or []
        summary = (f"{len(rows)} exported file(s) checked: {counts['pass']} pass, {counts['check']} to check, "
                   f"{counts['fail']} fail; originals unchanged {sum(o['unchanged'] for o in originals)}/{len(originals)}.")
        warnings = [f"{r['file']}: fails QC" for r in rows if r["verdict"] == "fail"]
        warnings += [f"original changed: {o['photo'][:12]}" for o in originals if not o["unchanged"]]
        return self.output(input_data, summary, rows, counts=counts, originals=originals, skipped=skipped,
                           report=os.path.join(reports, name + ".md"), warnings=warnings,
                           qc_status="FAIL" if failed or warnings else ("WARN" if counts["check"] else "PASS"))
