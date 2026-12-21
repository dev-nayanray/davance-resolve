"""Test shim: makes ``import DaVinciResolveScript`` return the stand-in, NOT Resolve.

Use only for tests and demonstrations:

    PYTHONPATH=<repo>/resolve_controller/standin:<repo>/resolve_controller python -m controller.main

FAKE_RESOLVE_VERSION   version to report, e.g. "20.2.3.6" (default 20.2.3.6)
FAKE_RESOLVE_CONTROL   optional file; write "close" to it to make the stand-in quit
                       (running renders fail, every call returns None) and "open"
                       to start it again with no project open.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fake_resolve import Resolve  # noqa: E402

_parts = (os.environ.get("FAKE_RESOLVE_VERSION") or "20.2.3.6").split(".")
_VERSION = tuple(int(p) for p in (_parts + ["0", "0", "0", "0"])[:4]) + ("",)
_INSTANCE = Resolve(version=_VERSION)


def _watch(path: str) -> None:
    last = ""
    while True:
        try:
            state = Path(path).read_text(encoding="utf-8").strip().lower()
        except OSError:
            state = ""
        if state != last:
            if state == "close":
                _INSTANCE.close()
            elif state == "open" and last == "close":
                _INSTANCE.reopen()
            last = state
        time.sleep(0.2)


if os.environ.get("FAKE_RESOLVE_CONTROL"):
    threading.Thread(target=_watch, args=(os.environ["FAKE_RESOLVE_CONTROL"],), daemon=True).start()


def scriptapp(name: str):
    return _INSTANCE if name == "Resolve" else None
