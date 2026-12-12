"""Write-safety guard: BackupProof must NEVER write to the backup drive.

All reads of the drive use ``open(path, "rb")``. Every place that writes (DB, logs, lock,
temp copies, generated config) first calls :func:`ensure_outside` with the drive root.
"""

from __future__ import annotations

import os
from pathlib import Path


class UnsafeWriteError(RuntimeError):
    """Raised when a write location would be on the protected backup drive."""


def _norm(path: os.PathLike[str] | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def is_within(child: os.PathLike[str] | str, parent: os.PathLike[str] | str) -> bool:
    """True if ``child`` equals ``parent`` or is inside it (case-insensitive on Windows)."""
    c = _norm(child)
    p = _norm(parent)
    if c == p:
        return True
    prefix = p if p.endswith(os.sep) else p + os.sep
    return c.startswith(prefix)


def ensure_outside(
    path: os.PathLike[str] | str,
    protected_root: os.PathLike[str] | str | None,
    what: str = "write location",
) -> Path:
    """Raise :class:`UnsafeWriteError` if ``path`` is on/inside ``protected_root``."""
    if protected_root is not None and is_within(path, protected_root):
        raise UnsafeWriteError(
            f"Refusing to use {what} {path!s}: it is inside the backup drive "
            f"{protected_root!s}, and BackupProof never writes to the backup drive."
        )
    return Path(path)
