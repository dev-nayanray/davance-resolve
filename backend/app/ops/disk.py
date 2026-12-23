"""Problems with the disk, said so a person can act on them (Phase 11).

A full or read-only disk is not fixed by trying again a few seconds later, so such a failure is not retried by the
worker: the step stops with the reason, and the owner presses "Try again" once there is room.
"""
from __future__ import annotations

import errno
from typing import Optional

DISK_FULL = "disk_full"
DISK_ERRNOS = {
    errno.ENOSPC: "the disk is full",
    getattr(errno, "EDQUOT", -1): "the disk quota is used up",
    errno.EROFS: "the disk is read-only",
}


def disk_problem(exc: BaseException) -> Optional[str]:
    """The reason to show for a disk problem, or None when `exc` is not one. The worker puts `disk_full:` before it."""
    seen = set()
    while exc is not None and id(exc) not in seen:  # the OSError may be wrapped by another error
        seen.add(id(exc))
        if isinstance(exc, OSError) and exc.errno in DISK_ERRNOS:
            where = f" ({exc.filename})" if getattr(exc, "filename", None) else ""
            return (f"{DISK_ERRNOS[exc.errno]}{where}. Free some space (or check the disk), "
                    "then press Try again. Nothing was delivered from this attempt.")
        exc = exc.__cause__ or exc.__context__
    return None
