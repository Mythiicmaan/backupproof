"""Read-only directory walk: totals, newest file, and a uniform random sample."""

from __future__ import annotations

import os
import random
from dataclasses import dataclass, field
from pathlib import Path

# Windows system folders found at a volume root; never part of a backup set.
SYSTEM_DIR_NAMES = frozenset({"system volume information", "$recycle.bin", "recycler", "$windows.~bt", "found.000"})


@dataclass(frozen=True)
class FileEntry:
    rel: str  # path relative to the set root, backslash separated
    size: int
    mtime: float


@dataclass
class ScanResult:
    file_count: int = 0
    total_bytes: int = 0
    newest_mtime: float | None = None
    newest_rel: str | None = None
    sample: list[FileEntry] = field(default_factory=list)
    denied_dirs: int = 0
    denied_examples: list[str] = field(default_factory=list)
    root_error: str | None = None  # the set root itself could not be listed


def _is_link(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        is_junction = getattr(entry, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def scan_tree(root: Path, sample_size: int, rng: random.Random) -> ScanResult:
    """Walk ``root`` once (no file contents are read).

    The sample uses reservoir sampling, so memory stays at ``sample_size`` entries no matter
    how many files the backup holds. Symlinks/junctions are not followed.
    """
    result = ScanResult()
    stack: list[tuple[str, str]] = [(os.fspath(root), "")]
    seen = 0
    while stack:
        abs_dir, rel_dir = stack.pop()
        try:
            it = os.scandir(abs_dir)
        except PermissionError as exc:
            if not rel_dir:
                result.root_error = f"access denied: {exc.strerror or exc}"
                return result
            result.denied_dirs += 1
            if len(result.denied_examples) < 5:
                result.denied_examples.append(rel_dir)
            continue
        except FileNotFoundError as exc:
            if not rel_dir:
                result.root_error = f"not found: {exc.strerror or exc}"
                return result
            continue  # vanished during the walk (backup tool pruning); ignore
        except OSError as exc:
            if not rel_dir:
                result.root_error = f"cannot list: {exc}"
                return result
            result.denied_dirs += 1
            if len(result.denied_examples) < 5:
                result.denied_examples.append(rel_dir)
            continue
        with it:
            for entry in it:
                rel = f"{rel_dir}\\{entry.name}" if rel_dir else entry.name
                if _is_link(entry):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in SYSTEM_DIR_NAMES:
                            stack.append((entry.path, rel))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                result.file_count += 1
                result.total_bytes += st.st_size
                if result.newest_mtime is None or st.st_mtime > result.newest_mtime:
                    result.newest_mtime = st.st_mtime
                    result.newest_rel = rel
                item = FileEntry(rel, st.st_size, st.st_mtime)
                if sample_size > 0:
                    if seen < sample_size:
                        result.sample.append(item)
                    else:
                        j = rng.randint(0, seen)
                        if j < sample_size:
                            result.sample[j] = item
                seen += 1
    rng.shuffle(result.sample)
    return result
