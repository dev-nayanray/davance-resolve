"""The Photo Engine Adapter: where a photo's edit recipe is carried out.

Two engines, chosen by the same switch as video rendering (RENDER_MODE):

- "resolve": DaVinci Resolve's Photo page, through the workstation controller (commands photo_album, photo_apply,
  photo_preview and photo_export). The controller runs them only after its probe passed on that Resolve.
- "local": the same recipe applied to the pixels on this machine with numpy and OpenCV. It is not Resolve: its looks
  and its retouching approximate Resolve's, it cannot develop RAW, and everything it makes says "local engine".

Both read the originals only; previews go to 08_Proxy_Media/photo and exports to 09_Exports/photos.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np
from PIL import Image, ImageCms

from app.photo import analysis
from app.photo import recipe as rc

LOCAL_NOTE = "local engine (numpy/OpenCV on this machine), not DaVinci Resolve"
PREVIEW_SIDE = 1600


class PhotoEngineError(Exception):
    """The engine could not do what was asked; the message says why, in plain words."""


def _srgb_icc() -> bytes:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def save_image(rgb: np.ndarray, path: str, *, alpha: Optional[np.ndarray] = None, fmt: str = "jpeg",
               bit_depth: int = 8, quality: int = 92, icc: bool = True, exif: Optional[bytes] = None) -> Dict[str, Any]:
    """Writes the picture; 16-bit PNG/TIFF go through OpenCV (Pillow cannot write 16-bit colour)."""
    import cv2

    os.makedirs(os.path.dirname(path), exist_ok=True)
    if fmt == "jpeg" and alpha is not None:
        alpha = None  # JPEG has no transparency; the caller asked for a PNG if it needs one
    if bit_depth == 16 and fmt in {"png", "tiff"}:
        data = np.clip(rgb, 0, 1)
        if alpha is not None:
            data = np.dstack([data, np.clip(alpha, 0, 1)])
            data = cv2.cvtColor((data * 65535).astype(np.uint16), cv2.COLOR_RGBA2BGRA)
        else:
            data = cv2.cvtColor((data * 65535).astype(np.uint16), cv2.COLOR_RGB2BGR)
        if not cv2.imwrite(path, data):
            raise PhotoEngineError(f"could not write {os.path.basename(path)}")
        return {"path": path, "format": fmt, "bit_depth": 16, "icc_profile": False,
                "note": "16-bit files are written without an ICC profile by the local engine"}
    img8 = np.clip(rgb, 0, 1)  # one working copy, scaled in place (same arithmetic, less memory; Phase 12)
    img8 *= 255
    img8 += 0.5
    img8 = img8.astype(np.uint8)
    image = Image.fromarray(img8, "RGB")
    if alpha is not None:
        image.putalpha(Image.fromarray((np.clip(alpha, 0, 1) * 255 + 0.5).astype(np.uint8), "L"))
    kwargs: Dict[str, Any] = {}
    if icc:
        kwargs["icc_profile"] = _srgb_icc()
    if exif:
        kwargs["exif"] = exif
    if fmt == "jpeg":
        image.save(path, "JPEG", quality=quality, subsampling=0 if quality >= 90 else 2, **kwargs)
    elif fmt == "png":
        image.save(path, "PNG", **kwargs)
    elif fmt == "tiff":
        image.save(path, "TIFF", compression="tiff_lzw", **kwargs)
    else:
        raise PhotoEngineError(f"unknown format {fmt!r}")
    return {"path": path, "format": fmt, "bit_depth": 8, "icc_profile": bool(icc)}


def _exif_of(path: str) -> Optional[bytes]:
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if 0x0112 in exif:
                exif[0x0112] = 1  # the picture is written upright
            return exif.tobytes() if len(exif) else None
    except Exception:  # noqa: BLE001
        return None


def _load_layer(path: Optional[str], shape) -> Optional[np.ndarray]:
    if not path or not os.path.isfile(path):
        return None
    import cv2

    with Image.open(path) as img:
        if img.mode == "RGBA":
            arr = np.asarray(img.getchannel("A"), dtype=np.float32) / 255.0
        else:
            arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    return cv2.resize(arr, (shape[1], shape[0]), interpolation=cv2.INTER_LINEAR)


class LocalPhotoEngine:
    name = "local"
    is_resolve = False
    note = LOCAL_NOTE

    def prepare(self, photos: List[Dict[str, Any]], album: str) -> Dict[str, Any]:
        return {"engine": self.name, "album": album, "photos": len(photos), "note": self.note}

    def apply(self, recipes: List[Dict[str, Any]], album: str, version: str) -> Dict[str, Any]:
        # Nothing to store: the local engine renders the recipe whenever a preview or an export is asked for.
        return {"engine": self.name, "applied": len(recipes), "version": version, "note": self.note}

    def _render(self, recipe: Dict[str, Any], long_side: Optional[int]):
        if recipe.get("raw"):
            raise PhotoEngineError(f"{recipe['file']} is RAW: the local engine cannot develop RAW; Resolve does")
        rgb = analysis.load_rgb(recipe["source_path"], long_side)
        layers = (recipe.get("composite") or {}).get("layers") or {}
        matte = _load_layer(layers.get("matte"), rgb.shape[:2])
        background = None
        if layers.get("background"):
            background = analysis.load_rgb(layers["background"], None)
        return rc.render(rgb, recipe, matte=matte, background=background)

    def preview(self, recipe: Dict[str, Any], out_path: str, long_side: int = PREVIEW_SIDE) -> Dict[str, Any]:
        rgb, alpha = self._render(recipe, long_side)
        fmt = "png" if alpha is not None else "jpeg"
        out_path = os.path.splitext(out_path)[0] + (".png" if fmt == "png" else ".jpg")
        info = save_image(rgb, out_path, alpha=alpha, fmt=fmt, quality=88)
        info.update(width=int(rgb.shape[1]), height=int(rgb.shape[0]), engine=self.name)
        return info

    def export(self, recipes: List[Dict[str, Any]], settings: Dict[str, Any], out_dir: str,
               designs: Optional[Callable[[Dict[str, Any], np.ndarray, str], List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
        files: List[Dict[str, Any]] = []
        skipped: List[Dict[str, str]] = []
        fmt, depth = settings.get("format", "jpeg"), int(settings.get("bit_depth", 8))
        for r in recipes:
            try:
                rgb, alpha = self._render(r, settings.get("long_side"))
            except PhotoEngineError as exc:
                skipped.append({"photo": r["photo"], "file": r["file"], "why": str(exc)})
                continue
            stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(r["file"])[0])
            ext = {"jpeg": ".jpg", "png": ".png", "tiff": ".tif"}[fmt if alpha is None or fmt != "jpeg" else "png"]
            this_fmt = "png" if alpha is not None and fmt == "jpeg" else fmt
            info = save_image(rgb, os.path.join(out_dir, stem + ext), alpha=alpha, fmt=this_fmt, bit_depth=depth,
                              quality=int(settings.get("quality", 92)),
                              exif=_exif_of(r["source_path"]) if settings.get("metadata", True) else None)
            info.update(photo=r["photo"], kind="photo", width=int(rgb.shape[1]), height=int(rgb.shape[0]),
                        transparent=alpha is not None)
            files.append(info)
            if designs is not None:
                full, _ = self._render({**r, "transform": {**r["transform"], "crop_box": None}}, None)
                files.extend(designs(r, full, out_dir))
        return {"engine": self.name, "files": files, "skipped": skipped, "note": self.note}


class ResolvePhotoEngine:
    """Sends the recipe to Resolve's Photo page through the workstation controller."""

    name = "resolve"
    is_resolve = True
    note = "DaVinci Resolve Photo page, through the workstation controller"

    def __init__(self, run_command: Callable[..., Dict[str, Any]], *, poll_seconds: float = 5.0,
                 timeout_seconds: float = 1800.0, sleep: Callable[[float], None] = time.sleep):
        # run_command(command, key=..., critical=..., **payload) -> the command's result value; raises on failure.
        self.run = run_command
        self.poll_seconds, self.timeout_seconds, self.sleep = poll_seconds, timeout_seconds, sleep
        self._opened = False

    def _open(self) -> None:
        """The project in Resolve is the one named for this project (created the first time)."""
        if not self._opened:
            self.run("open_project", key="photos", create_if_missing=True)
            self._opened = True

    def prepare(self, photos: List[Dict[str, Any]], album: str) -> Dict[str, Any]:
        self._open()
        return self.run("photo_album", key=album, album_name=album,
                        photos=[{"sha256": p["sha256"], "path": p["path"]} for p in photos])

    def apply(self, recipes: List[Dict[str, Any]], album: str, version: str) -> Dict[str, Any]:
        self._open()
        return self.run("photo_apply", key=f"{album}:{version}:{','.join(r['photo'][:12] for r in recipes)}",
                        album_name=album, version=version, recipes=[resolve_recipe(r) for r in recipes])

    def preview(self, recipe: Dict[str, Any], out_path: str, long_side: int = PREVIEW_SIDE) -> Dict[str, Any]:
        self._open()
        out_path = os.path.splitext(out_path)[0] + ".jpg"
        value = self.run("photo_preview", critical=False, key=out_path, file_path=recipe["source_path"],
                         output_path=out_path, max_dimension=long_side)
        return {"path": out_path, "format": "jpeg", "engine": self.name, **(value or {})}

    def export(self, recipes: List[Dict[str, Any]], settings: Dict[str, Any], out_dir: str, designs=None) -> Dict[str, Any]:
        """One album of just the photos to export, rendered with the settings; waits for the job."""
        self._open()
        album = f"{recipes[0].get('album') or 'photos'} export {os.path.basename(os.path.normpath(out_dir))}"
        sources = [r["source_path"] for r in recipes]
        started = self.run("photo_export", key=out_dir, album_name=album, target_dir=out_dir, settings=settings,
                           files=sources)
        waited = 0.0
        while True:
            status = self.run("photo_export_status", critical=False, key=f"{out_dir}:{waited:.0f}",
                              job_id=started["job_id"], target_dir=out_dir, files=sources)
            if status.get("status") == "completed":
                break
            if status.get("status") in {"failed", "cancelled"}:
                raise PhotoEngineError(f"the Resolve photo export {status['status']}: {status.get('error') or ''}".strip())
            if waited >= self.timeout_seconds:
                raise PhotoEngineError(f"the Resolve photo export did not finish in {self.timeout_seconds:.0f} s")
            self.sleep(self.poll_seconds)
            waited += self.poll_seconds
        by_source = {os.path.normcase(os.path.normpath(r["source_path"])): r for r in recipes}
        files = []
        for pair in status.get("photo_files") or []:
            recipe = by_source.get(os.path.normcase(os.path.normpath(pair["source_path"])))
            files.append({"path": pair["path"], "kind": "photo", "photo": recipe["photo"] if recipe else None,
                          "transparent": False})
        return {"engine": self.name, "files": files, "skipped": [], "note": self.note,
                "resolve": {"job_id": started["job_id"], "album": album}}


def resolve_recipe(recipe: Dict[str, Any]) -> Dict[str, Any]:
    """The recipe in Resolve's own terms: SetCDL strings, SetProperties keys, the composition and the effects."""
    props: Dict[str, Any] = {}
    look = (recipe.get("color") or {}).get("look") or "natural"
    if look != "natural":
        props.update(SourceLooksEnabled=True, SourceLookType=rc.LOOKS[look]["resolve"])
    transform = recipe.get("transform") or {}
    if transform.get("crop_ratio") in rc.RESOLVE_CROP_RATIOS:
        props.update(SourceCroppingEnabled=True, CropRatio=rc.RESOLVE_CROP_RATIOS[transform["crop_ratio"]])
    if transform.get("crop_box"):
        props.update(SourceCroppingEnabled=True, crop_box=transform["crop_box"])  # the controller turns it into pixels
    if transform.get("rotation"):
        props["RotationAngle"] = float(transform["rotation"])
    retouch = recipe.get("retouch") or {}
    composite = recipe.get("composite") or {}
    return {
        "file_path": recipe["source_path"], "photo": recipe["photo"],
        "cdl": {"NodeIndex": "1", **rc.cdl_strings(recipe["color"]["cdl"])},
        "properties": props,
        "effects": ["face_refinement"] if retouch.get("enabled") and retouch.get("regions") else [],
        "fusion_comps": [c for c in [composite.get("fusion_comp")] if c]
        + [o["fusion_comp"] for o in (recipe.get("design") or {}).get("outputs", []) if o.get("fusion_comp")],
    }


def engine_for(mode: str, run_command: Optional[Callable[..., Dict[str, Any]]] = None):
    if mode == "resolve":
        if run_command is None:
            raise PhotoEngineError("the Resolve photo engine needs the workstation controller")
        return ResolvePhotoEngine(run_command)
    return LocalPhotoEngine()
