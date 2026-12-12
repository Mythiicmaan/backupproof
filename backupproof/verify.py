"""Verify one sampled file: full read, temp copy + hash check, optional source comparison.

The backup file is only ever opened with ``open(path, "rb")``. The temp copy goes to a per-run
folder under ``%TEMP%`` (checked to be outside the backup drive) and is deleted right away.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backupproof.formats import FILEHISTORY, SOURCE_COMPARABLE, strip_fh_suffix
from backupproof.models import Problem, fail, warn
from backupproof.safety import ensure_outside
from backupproof.scan import FileEntry

log = logging.getLogger(__name__)

CHUNK = 1024 * 1024
MTIME_TOLERANCE_S = 2.0  # FAT/exFAT store mtimes with 2 s resolution
MIN_TEMP_FREE_BYTES = 512 * 1024 * 1024

# Outcomes
OK = "ok"
PARTIAL = "partial"  # budget ran out mid-file (not a failure)
READ_ERROR = "read_error"
VANISHED = "vanished"
CHANGED = "changed_during_check"
COPY_MISMATCH = "copy_mismatch"
SOURCE_MISMATCH = "source_mismatch"

# Source comparison states
SRC_NA = "n/a"
SRC_MATCH = "match"
SRC_MISMATCH = "mismatch"
SRC_CHANGED = "changed"  # source modified after the backup: comparison skipped
SRC_MISSING = "missing"
SRC_SKIPPED = "skipped"  # budget ran out
SRC_ERROR = "error"


@dataclass
class SampleResult:
    rel: str
    size: int
    outcome: str = OK
    sha256: str | None = None
    bytes_read: int = 0
    copied: bool = False
    copy_note: str | None = None
    source: str = SRC_NA
    error: str | None = None
    seconds: float = 0.0

    @property
    def problem(self) -> Problem | None:
        if self.outcome == READ_ERROR:
            return fail("read_error", f"cannot read {self.rel}: {self.error}")
        if self.outcome == COPY_MISMATCH:
            return fail("copy_mismatch", f"{self.rel}: restored copy does not match what was read")
        if self.outcome == SOURCE_MISMATCH:
            return fail("source_mismatch", f"{self.rel}: backup differs from the unchanged source file")
        if self.outcome == VANISHED:
            return warn("vanished", f"{self.rel} disappeared during the check (backup running?)")
        if self.outcome == CHANGED:
            return warn("changed_during_check", f"{self.rel} changed while being read (backup running?)")
        return None

    @property
    def completed(self) -> bool:
        return self.outcome not in (PARTIAL, VANISHED, CHANGED)


def _stream(f, deadline: float, clock: Callable[[], float], sink=None) -> tuple[str | None, int]:
    """Hash (and optionally copy) an open binary file. Returns (hexdigest or None if out of time, bytes)."""
    h = hashlib.sha256()
    buf = bytearray(CHUNK)
    view = memoryview(buf)
    n = 0
    while True:
        if clock() > deadline:
            return None, n
        k = f.readinto(buf)
        if not k:
            break
        h.update(view[:k])
        if sink is not None:
            sink.write(view[:k])
        n += k
    return h.hexdigest(), n


def copy_allowed(size: int, temp_dir: Path, copy_max_bytes: int) -> tuple[bool, str | None]:
    if size > copy_max_bytes:
        return False, f"not copied: larger than copy_max_mb ({copy_max_bytes // (1024 * 1024)} MB); read + hashed only"
    try:
        free = shutil.disk_usage(temp_dir).free
    except OSError as exc:
        return False, f"not copied: cannot check free space in temp folder ({exc})"
    if free - size < MIN_TEMP_FREE_BYTES:
        return False, "not copied: not enough free space in the temp folder; read + hashed only"
    return True, None


def source_path_for(source_root: Path, rel: str, fmt: str | None) -> Path:
    parts = rel.split("\\")
    if fmt == FILEHISTORY:
        parts[-1] = strip_fh_suffix(parts[-1])
    return Path(source_root, *parts)


def compare_source(
    source_root: Path, entry: FileEntry, fmt: str | None, digest: str, deadline: float, clock: Callable[[], float]
) -> str:
    src = source_path_for(source_root, entry.rel, fmt)
    try:
        st = os.stat(src)
    except FileNotFoundError:
        return SRC_MISSING
    except OSError:
        return SRC_ERROR
    if not stat.S_ISREG(st.st_mode):
        return SRC_MISSING
    if st.st_mtime > entry.mtime + MTIME_TOLERANCE_S:
        return SRC_CHANGED
    if st.st_size != entry.size:
        return SRC_MISMATCH
    try:
        with open(src, "rb") as f:
            src_digest, _ = _stream(f, deadline, clock)
    except OSError:
        return SRC_ERROR
    if src_digest is None:
        return SRC_SKIPPED
    return SRC_MATCH if src_digest == digest else SRC_MISMATCH


def verify_sample(
    set_root: Path,
    entry: FileEntry,
    *,
    temp_dir: Path,
    deadline: float,
    copy_max_bytes: int,
    protected_root: Path | None,
    source_root: Path | None = None,
    fmt: str | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> SampleResult:
    start = clock()
    res = SampleResult(rel=entry.rel, size=entry.size)
    path = Path(set_root, *entry.rel.split("\\"))
    tmp_path: Path | None = None
    try:
        try:
            f = open(path, "rb")  # read-only: the ONLY way BackupProof opens drive files
        except FileNotFoundError:
            res.outcome = VANISHED
            return res
        except PermissionError as exc:
            res.outcome, res.error = READ_ERROR, f"access denied ({exc.strerror or exc})"
            return res
        except OSError as exc:
            res.outcome, res.error = READ_ERROR, str(exc)
            return res

        with f:
            can_copy, res.copy_note = copy_allowed(entry.size, temp_dir, copy_max_bytes)
            sink = None
            if can_copy:
                ensure_outside(temp_dir, protected_root, "temp copy folder")
                try:
                    fd, name = tempfile.mkstemp(dir=temp_dir, suffix=".bpcopy")
                    tmp_path = Path(name)
                    sink = os.fdopen(fd, "wb")
                except OSError as exc:
                    can_copy, res.copy_note = False, f"not copied: cannot create temp file ({exc})"
            try:
                digest, n = _stream(f, deadline, clock, sink)
            except OSError as exc:  # I/O error mid-read: classic failing-drive signal
                res.outcome, res.error = READ_ERROR, f"I/O error while reading: {exc}"
                return res
            finally:
                if sink is not None:
                    sink.close()
        res.bytes_read = n
        if digest is None:
            res.outcome = PARTIAL
            return res
        res.sha256 = digest

        if n != entry.size:
            try:
                st = os.stat(path)
            except FileNotFoundError:
                res.outcome = VANISHED
                return res
            if st.st_size != entry.size or abs(st.st_mtime - entry.mtime) > 0.001:
                res.outcome = CHANGED
            else:
                res.outcome, res.error = READ_ERROR, f"read {n} bytes but the file is {entry.size} bytes"
            return res

        if can_copy and tmp_path is not None:
            with open(tmp_path, "rb") as cf:
                copy_digest, _ = _stream(cf, float("inf"), clock)
            res.copied = True
            if copy_digest != digest:
                res.outcome, res.error = COPY_MISMATCH, "temp copy hash differs from the drive read"
                return res

        if source_root is not None and fmt in SOURCE_COMPARABLE:
            res.source = compare_source(source_root, entry, fmt, digest, deadline, clock)
            if res.source == SRC_MISMATCH:
                res.outcome = SOURCE_MISMATCH
                return res
        res.outcome = OK
        return res
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("could not delete temp copy %s: %s", tmp_path, exc)
        res.seconds = clock() - start
