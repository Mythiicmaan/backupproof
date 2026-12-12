"""Locate the backup drive by volume serial number, label or letter (read-only metadata)."""

from __future__ import annotations

import logging
import os
import string
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backupproof.config import DriveConfig, normalize_serial
from backupproof.models import Problem, fail

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class VolumeInfo:
    root: str  # e.g. "H:\\"
    label: str
    serial: str  # "ABCD-1234"


@dataclass
class DriveResult:
    root: Path | None
    label: str | None = None
    serial: str | None = None
    identity_verified: bool = False  # True if label/serial matched the config
    problem: Problem | None = None

    @property
    def ok(self) -> bool:
        return self.problem is None and self.root is not None


def format_serial(value: int) -> str:
    return f"{(value >> 16) & 0xFFFF:04X}-{value & 0xFFFF:04X}"


def get_volume_info(root: str) -> VolumeInfo | None:
    """Volume label and serial for a volume root like ``H:\\`` (Windows only, read-only)."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    # Do not pop "insert a disk" dialogs for empty card readers.
    old_mode = kernel32.SetErrorMode(0x0001 | 0x8000)  # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX
    try:
        label = ctypes.create_unicode_buffer(261)
        fs_name = ctypes.create_unicode_buffer(261)
        serial = wintypes.DWORD()
        max_len = wintypes.DWORD()
        flags = wintypes.DWORD()
        ok = kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root),
            label,
            len(label),
            ctypes.byref(serial),
            ctypes.byref(max_len),
            ctypes.byref(flags),
            fs_name,
            len(fs_name),
        )
        if not ok:
            return None
        return VolumeInfo(root=root, label=label.value, serial=format_serial(serial.value))
    finally:
        kernel32.SetErrorMode(old_mode)


def list_volumes() -> list[VolumeInfo]:
    """All mounted drive letters with their label and serial (Windows only)."""
    if sys.platform != "win32":
        return []
    import ctypes

    mask = ctypes.windll.kernel32.GetLogicalDrives()
    volumes = []
    for i, letter in enumerate(string.ascii_uppercase):
        if letter in "AB" or not (mask >> i) & 1:
            continue
        info = get_volume_info(f"{letter}:\\")
        if info is not None:
            volumes.append(info)
    return volumes


def volume_root_of(path: str) -> str:
    """The volume root (``C:\\``) that contains ``path``."""
    if sys.platform == "win32":
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetVolumePathNameW(ctypes.c_wchar_p(os.path.abspath(path)), buf, len(buf)):
            return buf.value
    return os.path.splitdrive(os.path.abspath(path))[0] + os.sep


def _matches(info: VolumeInfo, label: str | None, serial: str | None) -> bool:
    if serial and normalize_serial(info.serial) != serial:
        return False
    if label and info.label.strip().casefold() != label.casefold():
        return False
    return True


def _describe(label: str | None, serial: str | None) -> str:
    bits = []
    if label:
        bits.append(f"label {label!r}")
    if serial:
        bits.append(f"serial {serial}")
    return " and ".join(bits)


def locate_drive(
    cfg: DriveConfig,
    *,
    volumes_fn: Callable[[], list[VolumeInfo]] = list_volumes,
    info_fn: Callable[[str], VolumeInfo | None] = get_volume_info,
    isdir_fn: Callable[[str], bool] = os.path.isdir,
) -> DriveResult:
    """Find the backup drive. Never writes anything; only reads volume metadata."""
    label, serial = cfg.label, cfg.serial
    want_identity = bool(label or serial)

    if cfg.root:
        root = Path(cfg.root)
        if not root.is_dir():
            return DriveResult(None, problem=fail("drive_missing", f"backup root {root} does not exist or is not a folder"))
        if not want_identity:
            return DriveResult(root)
        info = info_fn(volume_root_of(str(root)))
        if info is None or not _matches(info, label, serial):
            found = f"found label {info.label!r} serial {info.serial}" if info else "volume info unavailable"
            return DriveResult(None, problem=fail("drive_mismatch", f"{root} is not on the volume with {_describe(label, serial)} ({found})"))
        return DriveResult(root, info.label, info.serial, identity_verified=True)

    if want_identity:
        volumes = volumes_fn()
        matches = [v for v in volumes if _matches(v, label, serial)]
        if cfg.letter:
            matches.sort(key=lambda v: 0 if v.root.upper().startswith(cfg.letter.upper()) else 1)
        if matches:
            v = matches[0]
            if cfg.letter and not v.root.upper().startswith(cfg.letter.upper()):
                log.warning("backup drive found at %s instead of the expected %s", v.root, cfg.letter)
            return DriveResult(Path(v.root), v.label, v.serial, identity_verified=True)
        at_letter = next((v for v in volumes if cfg.letter and v.root.upper().startswith(cfg.letter.upper())), None)
        if at_letter is not None:
            return DriveResult(
                None,
                problem=fail(
                    "drive_mismatch",
                    f"{cfg.letter} is a different volume (label {at_letter.label!r}, serial {at_letter.serial}); "
                    f"expected {_describe(label, serial)}",
                ),
            )
        return DriveResult(None, problem=fail("drive_missing", f"no connected volume has {_describe(label, serial)}"))

    letter_root = f"{cfg.letter}\\"
    if not isdir_fn(letter_root):
        return DriveResult(None, problem=fail("drive_missing", f"drive {cfg.letter} is not connected"))
    info = info_fn(letter_root)
    return DriveResult(Path(letter_root), info.label if info else None, info.serial if info else None)
