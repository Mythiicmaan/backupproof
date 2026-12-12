"""Fingerprint the backup format of a folder from names and extensions only (no file contents)."""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from backupproof.scan import SYSTEM_DIR_NAMES

FILEHISTORY = "filehistory"
WINDOWS_IMAGE = "windows_image"
MACRIUM = "macrium"
VEEAM = "veeam"
MIRROR = "mirror"
EMPTY = "empty"
UNKNOWN = "unknown"

DESCRIPTIONS = {
    FILEHISTORY: "Windows File History",
    WINDOWS_IMAGE: "Windows system image (WindowsImageBackup)",
    MACRIUM: "Macrium Reflect image/file backup",
    VEEAM: "Veeam Agent backup",
    MIRROR: "plain file mirror/copy",
    EMPTY: "empty folder",
    UNKNOWN: "unknown (could not be read)",
}

# Suggested freshness limits for a new config (hours). Images are often weekly.
SUGGESTED_MAX_AGE_HOURS = {
    FILEHISTORY: 48,
    WINDOWS_IMAGE: 192,
    MACRIUM: 192,
    VEEAM: 48,
    MIRROR: 48,
    EMPTY: 48,
    UNKNOWN: 48,
}

# Formats whose files map 1:1 to source files (so a source SHA-256 comparison makes sense).
SOURCE_COMPARABLE = frozenset({FILEHISTORY, MIRROR})

MACRIUM_EXT = frozenset({".mrimg", ".mrimgx", ".mrbak", ".mrbakx"})
VEEAM_EXT = frozenset({".vbk", ".vib", ".vrb", ".vbm"})

# File History stores versions as "name (2026_12_01 10_00_00 UTC).ext".
FH_SUFFIX_RE = re.compile(r" \(\d{4}_\d{2}_\d{2} \d{2}_\d{2}_\d{2} UTC\)(?=\.[^.]*$|$)")
WIB_BACKUP_DIR_RE = re.compile(r"^backup \d{4}-\d{2}-\d{2} \d{6}$", re.IGNORECASE)


def strip_fh_suffix(name: str) -> str:
    """'report (2026_12_01 10_00_00 UTC).txt' -> 'report.txt'."""
    return FH_SUFFIX_RE.sub("", name, count=1)


@dataclass(frozen=True)
class FormatGuess:
    format: str
    evidence: str

    @property
    def description(self) -> str:
        return DESCRIPTIONS[self.format]


def detect_format(path: Path, *, max_entries: int = 5000, max_depth: int = 4) -> FormatGuess:
    """Guess the backup format of ``path`` by looking at a bounded number of directory entries."""
    name = path.name.lower()
    if name == "filehistory":
        return FormatGuess(FILEHISTORY, "folder is named FileHistory")
    if name == "windowsimagebackup":
        return FormatGuess(WINDOWS_IMAGE, "folder is named WindowsImageBackup")

    ext_counts: Counter[str] = Counter()
    files = 0
    fh_named = 0
    denied = False
    examined = 0
    queue: list[tuple[str, int]] = [(os.fspath(path), 0)]
    while queue and examined < max_entries:
        current, depth = queue.pop(0)
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except PermissionError:
            denied = True
            continue
        except OSError:
            continue
        child_dirs = set()
        for entry in entries:
            examined += 1
            lower = entry.name.lower()
            try:
                if entry.is_symlink():
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if lower in SYSTEM_DIR_NAMES:
                    continue
                child_dirs.add(lower)
                if lower == "windowsimagebackup":
                    return FormatGuess(WINDOWS_IMAGE, f"contains {entry.name}")
                if lower == "filehistory":
                    return FormatGuess(FILEHISTORY, f"contains {entry.name}")
                if WIB_BACKUP_DIR_RE.match(entry.name):
                    return FormatGuess(WINDOWS_IMAGE, f"contains image folder {entry.name!r}")
                if depth + 1 <= max_depth:
                    queue.append((entry.path, depth + 1))
            else:
                files += 1
                ext_counts[os.path.splitext(lower)[1]] += 1
                if FH_SUFFIX_RE.search(entry.name):
                    fh_named += 1
            if examined >= max_entries:
                break
        if {"configuration", "data"} <= child_dirs:
            return FormatGuess(FILEHISTORY, "has File History Configuration + Data folders")
        if "mediaid" in {e.name.lower() for e in entries} and any(
            e.name.lower().endswith(".vhdx") or e.name.lower().endswith(".vhd") for e in entries
        ):
            return FormatGuess(WINDOWS_IMAGE, "has MediaId + VHD(X) image files")

    macrium = sum(ext_counts[e] for e in MACRIUM_EXT)
    if macrium:
        return FormatGuess(MACRIUM, f"{macrium} Macrium file(s) (.mrimg/.mrbak)")
    veeam = sum(ext_counts[e] for e in VEEAM_EXT)
    if veeam:
        return FormatGuess(VEEAM, f"{veeam} Veeam file(s) (.vbk/.vib/.vbm)")
    if files and fh_named * 2 >= files:
        return FormatGuess(FILEHISTORY, f"{fh_named} of {files} files carry File History version stamps")
    if files:
        return FormatGuess(MIRROR, f"{files} plain file(s) seen")
    if denied:
        return FormatGuess(UNKNOWN, "access denied")
    return FormatGuess(EMPTY, "no files found")
