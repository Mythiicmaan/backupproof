import random
from collections import Counter

import pytest

from backupproof import formats
from backupproof.formats import detect_format, strip_fh_suffix
from backupproof.scan import scan_tree
from tests.fakedrive import make_fake_drive


@pytest.fixture
def drive(tmp_path):
    return make_fake_drive(tmp_path / "drive")


@pytest.mark.parametrize(
    "rel, expected",
    [
        ("FileHistory", formats.FILEHISTORY),
        ("FileHistory/alice/DESKTOP-FAKE", formats.FILEHISTORY),  # Configuration + Data siblings
        ("WindowsImageBackup", formats.WINDOWS_IMAGE),
        ("WindowsImageBackup/DESKTOP-FAKE", formats.WINDOWS_IMAGE),
        ("Macrium", formats.MACRIUM),
        ("Veeam", formats.VEEAM),
        ("Mirror", formats.MIRROR),
    ],
)
def test_detect_format(drive, rel, expected):
    assert detect_format(drive["root"] / rel).format == expected


def test_detect_empty_and_fh_named_files(tmp_path):
    (tmp_path / "empty").mkdir()
    assert detect_format(tmp_path / "empty").format == formats.EMPTY
    fh = tmp_path / "loose"
    fh.mkdir()
    (fh / "a (2026_01_01 01_02_03 UTC).txt").write_text("x")
    (fh / "b (2026_01_01 01_02_03 UTC).docx").write_text("y")
    assert detect_format(fh).format == formats.FILEHISTORY


def test_strip_fh_suffix():
    assert strip_fh_suffix("report (2026_12_01 10_00_00 UTC).txt") == "report.txt"
    assert strip_fh_suffix("Makefile (2026_12_01 10_00_00 UTC)") == "Makefile"
    assert strip_fh_suffix("plain.txt") == "plain.txt"


def test_scan_totals_and_newest(drive):
    mirror = drive["mirror"]
    res = scan_tree(mirror, sample_size=5, rng=random.Random(1))
    files = [p for p in mirror.rglob("*") if p.is_file()]
    assert res.file_count == len(files) == 12
    assert res.total_bytes == sum(p.stat().st_size for p in files)
    newest = max(files, key=lambda p: p.stat().st_mtime)
    assert res.newest_rel == str(newest.relative_to(mirror))
    assert len(res.sample) == 5
    assert len({e.rel for e in res.sample}) == 5


def test_scan_skips_system_dirs_at_root(drive):
    res = scan_tree(drive["root"], sample_size=1000, rng=random.Random(1))
    assert not any("System Volume Information" in e.rel for e in res.sample)
    assert res.file_count == len(res.sample)


def test_sample_is_reproducible_and_roughly_uniform(tmp_path):
    for i in range(20):
        (tmp_path / f"f{i:02d}").write_bytes(b"x")
    a = scan_tree(tmp_path, 5, random.Random(42))
    b = scan_tree(tmp_path, 5, random.Random(42))
    assert [e.rel for e in a.sample] == [e.rel for e in b.sample]
    counts = Counter()
    rng = random.Random(0)
    for _ in range(2000):
        for e in scan_tree(tmp_path, 5, rng).sample:
            counts[e.rel] += 1
    # each file expected 2000 * 5/20 = 500 times
    assert min(counts.values()) > 400 and max(counts.values()) < 600


def test_scan_missing_root(tmp_path):
    res = scan_tree(tmp_path / "nope", 5, random.Random(0))
    assert res.root_error and "not found" in res.root_error


def test_scan_counts_denied_subdirs(tmp_path, monkeypatch):
    import os

    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "a.txt").write_text("a")
    (tmp_path / "locked").mkdir()
    real_scandir = os.scandir

    def fake_scandir(path):
        if str(path).endswith("locked"):
            raise PermissionError(13, "Access is denied")
        return real_scandir(path)

    monkeypatch.setattr("backupproof.scan.os.scandir", fake_scandir)
    res = scan_tree(tmp_path, 5, random.Random(0))
    assert res.file_count == 1
    assert res.denied_dirs == 1 and res.denied_examples == ["locked"]
