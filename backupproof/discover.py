"""``backupproof discover``: read-only scan of the drive's top-level folders → suggested config."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from backupproof import formats
from backupproof.formats import FormatGuess, detect_format
from backupproof.scan import SYSTEM_DIR_NAMES

_HIDDEN_SYSTEM = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM if hasattr(stat, "FILE_ATTRIBUTE_HIDDEN") else 0x6


@dataclass
class DiscoveredSet:
    name: str
    rel: str
    guess: FormatGuess
    subfolders: list[str] = field(default_factory=list)  # immediate subfolders (names only)


def _subfolders(path: str) -> list[str]:
    try:
        with os.scandir(path) as it:
            return sorted(
                (e.name for e in it if not e.is_symlink() and e.is_dir(follow_symlinks=False)
                 and e.name.lower() not in SYSTEM_DIR_NAMES),
                key=str.lower,
            )
    except OSError:
        return []


@dataclass
class Discovery:
    root: Path
    letter: str | None = None
    label: str | None = None
    serial: str | None = None
    sets: list[DiscoveredSet] = field(default_factory=list)
    loose_files: int = 0
    skipped: list[str] = field(default_factory=list)


def slugify(name: str, used: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "set"
    base = base[:48]
    candidate, n = base, 2
    while candidate in used:
        candidate = f"{base}-{n}"
        n += 1
    used.add(candidate)
    return candidate


def _is_hidden_system(entry: os.DirEntry) -> bool:
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return False
    return (attrs & _HIDDEN_SYSTEM) == _HIDDEN_SYSTEM


def discover(root: Path, *, letter: str | None = None, label: str | None = None, serial: str | None = None) -> Discovery:
    """List top-level folders of ``root`` and fingerprint each. Reads directory listings only."""
    d = Discovery(root=root, letter=letter, label=label, serial=serial)
    used: set[str] = set()
    with os.scandir(root) as it:
        entries = sorted(it, key=lambda e: e.name.lower())
    for entry in entries:
        try:
            if entry.is_symlink():
                d.skipped.append(entry.name)
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            d.skipped.append(entry.name)
            continue
        if not is_dir:
            d.loose_files += 1
            continue
        if entry.name.lower() in SYSTEM_DIR_NAMES or _is_hidden_system(entry):
            d.skipped.append(entry.name)
            continue
        guess = detect_format(Path(entry.path))
        d.sets.append(DiscoveredSet(slugify(entry.name, used), entry.name, guess, _subfolders(entry.path)))
    if not d.sets:
        fmt = formats.MIRROR if d.loose_files else formats.EMPTY
        d.sets.append(DiscoveredSet("drive-root", "", FormatGuess(fmt, "no top-level folders; whole drive as one set")))
    return d


def toml_str(value: str) -> str:
    """Render a TOML string; literal (single-quoted) when possible so backslashes stay readable."""
    if "'" not in value and not any(ord(c) < 32 or c == "\x7f" for c in value):
        return f"'{value}'"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = re.sub(r"[\x00-\x1f\x7f]", lambda m: f"\\u{ord(m.group()):04x}", escaped)
    return f'"{escaped}"'


def render_config(d: Discovery) -> str:
    lines = [
        "# BackupProof config suggested by `backupproof discover`.",
        "# Review every value, then save as %LOCALAPPDATA%\\BackupProof\\config.toml.",
        "# BackupProof only READS the backup drive; it never writes to it.",
        "",
        "[drive]",
    ]
    lines.append(f"letter = {toml_str(d.letter)}" if d.letter else "# letter = 'H:'")
    lines.append(f"label = {toml_str(d.label)}" if d.label else "# label = 'BACKUPDRIVE'   # volume label (not detected)")
    lines.append(f"serial = {toml_str(d.serial)}" if d.serial else "# serial = 'ABCD-1234'     # volume serial (not detected)")
    if not (d.letter or d.label or d.serial):
        lines.append(f"root = {toml_str(str(d.root))}")
    lines += [
        "",
        "[check]",
        "sample_size = 50",
        "sample_budget_seconds = 600",
        "drop_threshold_pct = 20",
        "copy_max_mb = 4096",
        "catch_up_hours = 20",
        "realert_hours = 72",
        "summary_weekday = 'sunday'",
        "",
        "[email]",
        "enabled = true",
        "smtp_host = 'smtp.gmail.com'",
        "smtp_port = 587",
        "security = 'starttls'",
        "sender = 'sender@example.com'      # replace with your Gmail address",
        "recipient = 'you@example.com'      # replace with where alerts should go",
        "keyring_service = 'homeapps-smtp'",
    ]
    if d.skipped:
        lines += ["", f"# Skipped system/hidden entries: {', '.join(sorted(d.skipped))}"]
    if d.loose_files and any(s.rel for s in d.sets):
        lines.append(f"# {d.loose_files} loose file(s) at the drive root are not part of any set.")
    for s in d.sets:
        fmt = s.guess.format
        lines += [
            "",
            f"# detected: {s.guess.description} ({s.guess.evidence})",
            "[[sets]]",
            f"name = {toml_str(s.name)}",
            f"path = {toml_str(s.rel)}",
            f"format = {toml_str(fmt)}",
            f"max_age_hours = {formats.SUGGESTED_MAX_AGE_HOURS[fmt]}",
        ]
        if fmt in (formats.WINDOWS_IMAGE, formats.MACRIUM, formats.VEEAM):
            lines.append("drop_threshold_pct = 0   # image retention makes file counts swing; rely on freshness")
        if fmt == formats.WINDOWS_IMAGE:
            lines.append("# WindowsImageBackup is usually readable by Administrators only; see README troubleshooting.")
        if fmt in formats.SOURCE_COMPARABLE:
            lines.append("# source = 'C:\\path\\to\\original'   # optional: SHA-256 compare against the source")
        if fmt == formats.UNKNOWN:
            lines.append("# Could not read this folder without admin rights; consider removing this set.")
        if fmt == formats.MIRROR and len(s.subfolders) >= 2:
            shown = ", ".join(s.subfolders[:5]) + (", ..." if len(s.subfolders) > 5 else "")
            example = f"{s.rel}\\{s.subfolders[0]}"
            lines += [
                f"# This folder has {len(s.subfolders)} subfolders ({shown}).",
                "# If each one is a separate backup (e.g. one per app), replace this set with one",
                f"# set per subfolder, e.g. path = {toml_str(example)}, so an alert names the exact one",
                "# that stopped. A single set only notices when ALL of them stop.",
            ]
    return "\n".join(lines) + "\n"
