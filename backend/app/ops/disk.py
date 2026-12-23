"""Problems with the machine (a full disk, not enough memory), said so a person can act on them (Phases 11, 12).

Neither is fixed by trying again a few seconds later, so such a failure is not retried by the worker: the step stops
with the reason, and the owner presses "Try again" once there is room.
"""
from __future__ import annotations

import errno
from typing import Optional, Tuple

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


OUT_OF_MEMORY = "out_of_memory"
MACHINE_PROBLEMS = (DISK_FULL, OUT_OF_MEMORY)
# How running out of memory shows up: Python, Windows ("the paging file is too small", error 1455), ffmpeg (-12).
MEMORY_SIGNS = ("cannot allocate memory", "paging file is too small", "out of memory", "memory allocation",
                "std::bad_alloc", "memoryerror")
WINDOWS_NO_PAGING_FILE = 1455


def memory_problem_text(message: Optional[str]) -> Optional[str]:
    """The reason to show when an error's text says memory ran out (for example ffmpeg's), or None."""
    if not message or not any(sign in message.lower() for sign in MEMORY_SIGNS):
        return None
    return ("the computer ran out of memory during this step. Close other programs (or set FFMPEG_THREADS=2 for "
            "renders), then press Try again. Nothing was delivered from this attempt.")


def memory_problem(exc: BaseException) -> Optional[str]:
    """The reason to show for running out of memory, or None when `exc` is not that."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if (isinstance(exc, MemoryError)
                or (isinstance(exc, OSError) and (exc.errno == errno.ENOMEM
                                                  or getattr(exc, "winerror", None) == WINDOWS_NO_PAGING_FILE))):
            return memory_problem_text("out of memory")
        if memory_problem_text(str(exc)):
            return memory_problem_text(str(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def machine_problem(exc: BaseException) -> Optional[Tuple[str, str]]:
    """(kind, reason) for a full disk or no memory, else None. The worker puts `kind:` before the reason."""
    disk = disk_problem(exc)
    if disk:
        return DISK_FULL, disk
    memory = memory_problem(exc)
    return (OUT_OF_MEMORY, memory) if memory else None
