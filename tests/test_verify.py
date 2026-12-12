import io
import os
from pathlib import Path

import pytest

from backupproof import verify
from backupproof.scan import FileEntry
from tests.fakedrive import make_fake_drive, make_read_only, make_writable, snapshot

BIG = 10**12


@pytest.fixture
def drive(tmp_path):
    d = make_fake_drive(tmp_path / "drive")
    make_read_only(d["root"])
    before = snapshot(d["root"])
    yield d
    assert snapshot(d["root"]) == before, "the fake backup drive was modified"
    make_writable(d["root"])


@pytest.fixture
def tempdir(tmp_path):
    t = tmp_path / "run-temp"
    t.mkdir()
    yield t
    assert list(t.iterdir()) == [], "temp copies were left behind"


def entry_for(set_root: Path, rel: str) -> FileEntry:
    st = (set_root / rel).stat()
    return FileEntry(rel.replace("/", "\\"), st.st_size, st.st_mtime)


def run(set_root, entry, tempdir, protected, **kw):
    kw.setdefault("deadline", BIG)
    kw.setdefault("copy_max_bytes", BIG)
    return verify.verify_sample(set_root, entry, temp_dir=tempdir, protected_root=protected, **kw)


def test_ok_with_copy_and_source_match(drive, tempdir):
    mirror = drive["mirror"]
    e = entry_for(mirror, "2026/album0/img000.jpg")
    r = run(mirror, e, tempdir, drive["root"], source_root=drive["source"], fmt="mirror")
    assert r.outcome == verify.OK and r.copied and r.source == verify.SRC_MATCH
    assert r.bytes_read == e.size and len(r.sha256) == 64
    assert r.problem is None


def test_copy_skipped_when_too_big(drive, tempdir):
    mirror = drive["mirror"]
    e = entry_for(mirror, "2026/album0/img000.jpg")
    r = run(mirror, e, tempdir, drive["root"], copy_max_bytes=10)
    assert r.outcome == verify.OK and not r.copied and "copy_max_mb" in r.copy_note


def test_source_mismatch_is_fail(tmp_path, tempdir):
    backup = tmp_path / "b"
    source = tmp_path / "s"
    for d in (backup, source):
        d.mkdir()
    (backup / "f.bin").write_bytes(b"hello world")
    (source / "f.bin").write_bytes(b"hellO world")  # bit rot, same size
    t = 1_700_000_000
    os.utime(backup / "f.bin", (t, t))
    os.utime(source / "f.bin", (t, t))
    r = run(backup, entry_for(backup, "f.bin"), tempdir, backup, source_root=source, fmt="mirror")
    assert r.outcome == verify.SOURCE_MISMATCH and r.problem.severity == "FAIL"


def test_source_changed_after_backup_is_skipped(tmp_path, tempdir):
    backup, source = tmp_path / "b", tmp_path / "s"
    backup.mkdir()
    source.mkdir()
    (backup / "f.txt").write_bytes(b"v1")
    (source / "f.txt").write_bytes(b"v2 edited")
    os.utime(backup / "f.txt", (1_700_000_000, 1_700_000_000))
    os.utime(source / "f.txt", (1_700_090_000, 1_700_090_000))
    r = run(backup, entry_for(backup, "f.txt"), tempdir, backup, source_root=source, fmt="mirror")
    assert r.outcome == verify.OK and r.source == verify.SRC_CHANGED


def test_source_missing_and_not_comparable(drive, tempdir):
    mirror = drive["mirror"]
    e = entry_for(mirror, "2026/album0/img000.jpg")
    r = run(mirror, e, tempdir, drive["root"], source_root=drive["root"] / "nowhere", fmt="mirror")
    assert r.outcome == verify.OK and r.source == verify.SRC_MISSING
    r = run(mirror, e, tempdir, drive["root"], source_root=drive["source"], fmt="macrium")
    assert r.source == verify.SRC_NA


def test_filehistory_suffix_maps_to_source(tmp_path, tempdir):
    backup, source = tmp_path / "b", tmp_path / "s"
    (backup / "docs").mkdir(parents=True)
    (source / "docs").mkdir(parents=True)
    (backup / "docs" / "notes (2026_12_01 10_00_00 UTC).txt").write_bytes(b"same")
    (source / "docs" / "notes.txt").write_bytes(b"same")
    t = 1_700_000_000
    os.utime(backup / "docs" / "notes (2026_12_01 10_00_00 UTC).txt", (t, t))
    os.utime(source / "docs" / "notes.txt", (t, t))
    e = entry_for(backup, "docs/notes (2026_12_01 10_00_00 UTC).txt")
    r = run(backup, e, tempdir, backup, source_root=source, fmt="filehistory")
    assert r.source == verify.SRC_MATCH


def test_budget_exhausted_is_partial(drive, tempdir):
    mirror = drive["mirror"]
    e = entry_for(mirror, "2026/album0/img000.jpg")
    r = run(mirror, e, tempdir, drive["root"], deadline=-1.0)
    assert r.outcome == verify.PARTIAL and r.problem is None and not r.completed


def test_partial_after_first_chunk(tmp_path, tempdir):
    (tmp_path / "big.bin").write_bytes(os.urandom(verify.CHUNK * 3))
    ticks = iter(range(100))
    r = run(tmp_path, entry_for(tmp_path, "big.bin"), tempdir, tmp_path / "x", deadline=2, clock=lambda: next(ticks))
    assert r.outcome == verify.PARTIAL and 0 < r.bytes_read < verify.CHUNK * 3


def test_vanished_file_is_warn(drive, tempdir):
    e = FileEntry("2026\\gone.jpg", 10, 0.0)
    r = run(drive["mirror"], e, tempdir, drive["root"])
    assert r.outcome == verify.VANISHED and r.problem.severity == "WARN"


def test_io_error_is_fail(drive, tempdir, monkeypatch):
    mirror = drive["mirror"]
    e = entry_for(mirror, "2026/album0/img000.jpg")
    real_open = open

    class Broken(io.RawIOBase):
        def readinto(self, b):
            raise OSError(5, "The request could not be performed because of an I/O device error")

    def fake_open(path, mode="r", *a, **k):
        if str(path).endswith("img000.jpg"):
            assert mode == "rb", "drive files must be opened read-only"
            return Broken()
        return real_open(path, mode, *a, **k)

    monkeypatch.setattr(verify, "open", fake_open, raising=False)
    r = run(mirror, e, tempdir, drive["root"])
    assert r.outcome == verify.READ_ERROR and r.problem.code == "read_error"


def test_copy_mismatch_detected(drive, tempdir, monkeypatch):
    mirror = drive["mirror"]
    e = entry_for(mirror, "2026/album0/img000.jpg")
    real_fdopen = os.fdopen

    class Corrupting:
        def __init__(self, fobj):
            self.f = fobj

        def write(self, data):
            data = bytearray(data)
            data[0] ^= 0xFF
            return self.f.write(data)

        def close(self):
            self.f.close()

    monkeypatch.setattr(verify.os, "fdopen", lambda fd, mode: Corrupting(real_fdopen(fd, mode)))
    r = run(mirror, e, tempdir, drive["root"])
    assert r.outcome == verify.COPY_MISMATCH and r.problem.severity == "FAIL"


def test_temp_dir_on_drive_is_refused(drive):
    from backupproof.safety import UnsafeWriteError

    mirror = drive["mirror"]
    e = entry_for(mirror, "2026/album0/img000.jpg")
    with pytest.raises(UnsafeWriteError):
        run(mirror, e, drive["root"], drive["root"])
