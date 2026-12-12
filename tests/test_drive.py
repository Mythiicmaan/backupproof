"""Drive detection with a fake volume list. No real volumes are ever queried."""

from pathlib import Path

from backupproof.config import DriveConfig
from backupproof.drive import VolumeInfo, format_serial, locate_drive

VOLS = [
    VolumeInfo("C:\\", "System", "1111-2222"),
    VolumeInfo("H:\\", "BACKUPDRIVE", "ABCD-1234"),
    VolumeInfo("K:\\", "OTHER", "5555-6666"),
]


def no_real_calls(*_a, **_k):
    raise AssertionError("must not query real volumes")


def locate(cfg, vols=VOLS, isdir=None):
    return locate_drive(
        cfg,
        volumes_fn=lambda: list(vols),
        info_fn=lambda root: next((v for v in vols if v.root == root), None),
        isdir_fn=isdir or (lambda root: any(v.root == root for v in vols)),
    )


def test_format_serial():
    assert format_serial(0xABCD1234) == "ABCD-1234"


def test_by_serial_even_on_another_letter():
    moved = [VolumeInfo("E:\\", "BACKUPDRIVE", "ABCD-1234")]
    r = locate(DriveConfig(letter="H:", serial="ABCD-1234"), vols=moved)
    assert r.ok and r.root == Path("E:\\") and r.identity_verified


def test_by_label_case_insensitive():
    r = locate(DriveConfig(letter=None, label="backupdrive"))
    assert r.ok and r.root == Path("H:\\") and r.serial == "ABCD-1234"


def test_wrong_volume_at_letter_is_mismatch():
    r = locate(DriveConfig(letter="K:", serial="9999-9999"))
    assert not r.ok and r.problem.code == "drive_mismatch"
    assert "K:" in r.problem.message


def test_not_connected():
    r = locate(DriveConfig(letter="H:", label="BACKUPDRIVE"), vols=VOLS[:1])
    assert not r.ok and r.problem.code == "drive_missing"
    assert r.problem.severity == "FAIL"


def test_letter_only_unverified():
    r = locate(DriveConfig(letter="H:"))
    assert r.ok and r.root == Path("H:\\") and not r.identity_verified


def test_letter_only_missing():
    r = locate(DriveConfig(letter="Q:"))
    assert r.problem.code == "drive_missing"


def test_explicit_root(tmp_path):
    r = locate_drive(DriveConfig(root=str(tmp_path)), volumes_fn=no_real_calls, info_fn=no_real_calls, isdir_fn=no_real_calls)
    assert r.ok and r.root == tmp_path


def test_explicit_root_missing(tmp_path):
    r = locate_drive(DriveConfig(root=str(tmp_path / "gone")), volumes_fn=no_real_calls, info_fn=no_real_calls)
    assert r.problem.code == "drive_missing"


def test_explicit_root_with_identity_check(tmp_path):
    info = VolumeInfo("Z:\\", "BACKUPDRIVE", "ABCD-1234")
    ok = locate_drive(DriveConfig(root=str(tmp_path), serial="ABCD-1234"), volumes_fn=no_real_calls, info_fn=lambda r: info)
    assert ok.ok and ok.identity_verified
    bad = locate_drive(DriveConfig(root=str(tmp_path), label="NOPE"), volumes_fn=no_real_calls, info_fn=lambda r: info)
    assert bad.problem.code == "drive_mismatch"
