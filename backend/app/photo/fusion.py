"""Fusion compositions for a photo's layers: what Agent 16 composites and Agent 17 designs, kept editable in Resolve.

Resolve saves no layered files (no PSD). Each layer is therefore a file of its own (the matte as a PNG with alpha,
the background, the text) and a Fusion composition puts them together; Resolve loads it onto the photo with
PhotoAlbumItem.ImportFusionComp, where every layer can still be changed. The composition is written in Fusion's
saved-composition syntax; it has not been loaded into a real Resolve yet (NOT VERIFIED until the workstation probe).
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional


def _lua_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _input(name: str, value: Any) -> str:
    if isinstance(value, (list, tuple)):
        value = "{ " + ", ".join(f"{v:g}" if isinstance(v, (int, float)) else str(v) for v in value) + " }"
    elif isinstance(value, str):
        value = _lua_string(value)
    elif isinstance(value, bool):
        value = "1" if value else "0"
    else:
        value = f"{value:g}"
    return f"\t\t\t\t{name} = Input {{ Value = {value}, }},"


def _link(name: str, source: str) -> str:
    return f'\t\t\t\t{name} = Input {{ SourceOp = "{source}", Source = "Output", }},'


def _tool(name: str, kind: str, inputs: List[str], pos: int, extra: str = "") -> str:
    return (f"\t\t{name} = {kind} {{\n{extra}\t\t\tInputs = {{\n" + "\n".join(inputs) +
            f"\n\t\t\t}},\n\t\t\tViewInfo = OperatorInfo {{ Pos = {{ {pos * 110}, 0 }} }},\n\t\t}},")


def _loader(name: str, path: str, pos: int) -> str:
    fmt = "PNGFormat" if path.lower().endswith(".png") else "JpegFormat" if path.lower().endswith((".jpg", ".jpeg")) \
        else "TiffFormat"
    clip = (f"\t\t\tClips = {{\n\t\t\t\tClip {{\n\t\t\t\t\tID = \"Clip1\",\n\t\t\t\t\tFilename = {_lua_string(path)},\n"
            f"\t\t\t\t\tFormatID = \"{fmt}\",\n\t\t\t\t\tStartFrame = -1,\n\t\t\t\t\tLengthSetManually = true,\n"
            "\t\t\t\t\tTrimIn = 0,\n\t\t\t\t\tTrimOut = 0,\n\t\t\t\t\tGlobalStart = 0,\n\t\t\t\t\tGlobalEnd = 0,\n"
            "\t\t\t\t\tLength = 1,\n\t\t\t\t},\n\t\t\t},\n")
    return _tool(name, "Loader", [], pos, extra=clip)


def composition(layers: Dict[str, Any], *, text: Optional[Dict[str, Any]] = None) -> str:
    """The composition text. `layers` may hold "matte" (PNG with alpha), "background" (a picture) or
    "background_colour" ([r, g, b] 0..1); `text` may hold {"text", "size", "center": [x, y], "colour": [r, g, b]}.

    The photo itself comes in as MediaIn1 (the album item) and the result leaves as MediaOut1.
    """
    tools: List[str] = []
    pos = 1
    current = "MediaIn1"
    tools.append(_tool("MediaIn1", "MediaIn", [], 0))
    if layers.get("matte"):
        tools.append(_loader("Matte", layers["matte"], pos))
        pos += 1
        if layers.get("background"):
            tools.append(_loader("BackgroundLayer", layers["background"], pos))
        else:
            r, g, b = layers.get("background_colour") or [1.0, 1.0, 1.0]
            tools.append(_tool("BackgroundLayer", "Background", [
                _input("TopLeftRed", r), _input("TopLeftGreen", g), _input("TopLeftBlue", b), _input("TopLeftAlpha", 1),
                _input("UseFrameFormatSettings", 0)], pos))
        pos += 1
        tools.append(_tool("SubjectOverBackground", "Merge", [
            _link("Background", "BackgroundLayer"), _link("Foreground", current), _link("EffectMask", "Matte")], pos))
        current = "SubjectOverBackground"
        pos += 1
    if text and text.get("text"):
        r, g, b = text.get("colour") or [1.0, 1.0, 1.0]
        tools.append(_tool("DesignText", "TextPlus", [
            _input("StyledText", text["text"]), _input("Size", float(text.get("size", 0.06))),
            _input("Center", list(text.get("center", [0.5, 0.12]))),
            _input("Red1", r), _input("Green1", g), _input("Blue1", b)], pos))
        pos += 1
        tools.append(_tool("TextOverPhoto", "Merge", [_link("Background", current), _link("Foreground", "DesignText")], pos))
        current = "TextOverPhoto"
        pos += 1
    tools.append(_tool("MediaOut1", "MediaOut", [_link("Input", current)], pos))
    return "Composition {\n\tCurrentTime = 0,\n\tTools = ordered() {\n" + "\n".join(tools) + "\n\t},\n}\n"


def write(path: str, layers: Dict[str, Any], *, text: Optional[Dict[str, Any]] = None) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(composition(layers, text=text))
    return path


def referenced_files(comp_text: str) -> List[str]:
    """The layer files a composition loads (for Agent 18's "every layer is still there" check)."""
    import re

    return [m.replace("\\\\", "\\") for m in re.findall(r'Filename = "((?:[^"\\]|\\.)*)"', comp_text)]
