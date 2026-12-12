"""Build a fake backup drive (fake data only) inside a pytest temp dir."""

from __future__ import annotations

import hashlib
import os
import random
import stat
import time
from pathlib import Path

DAY = 86400.0


def _write(path: Path, data: bytes, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))


def make_fake_drive(root: Path, now: float | None = None, *, seed: int = 7) -> dict:
    """Create a drive with one set per supported format, plus a fake source for the mirror.

    Returns a dict with paths of interest.
    """
    now = time.time() if now is None else now
    rng = random.Random(seed)
    recent = now - 3600  # 1 h old
    old = now - 30 * DAY

    def blob(n: int) -> bytes:
        return rng.randbytes(n)

    # File History
    fh = root / "FileHistory" / "alice" / "DESKTOP-FAKE"
    _write(fh / "Configuration" / "Config1.xml", b"<config/>", recent)
    _write(fh / "Configuration" / "Catalog1.edb", blob(2048), recent)
    docs = fh / "Data" / "C" / "Users" / "alice" / "Documents"
    _write(docs / "notes (2026_11_01 10_00_00 UTC).txt", b"old notes", old)
    _write(docs / "notes (2026_12_01 10_00_00 UTC).txt", b"new notes", recent)
    _write(docs / "budget (2026_12_01 10_00_00 UTC).csv", b"a,b\n1,2\n", recent)

    # Windows system image
    wib = root / "WindowsImageBackup" / "DESKTOP-FAKE"
    _write(wib / "MediaId", blob(16), recent)
    _write(wib / "Backup 2026-12-01 020000" / "0d1f-fake.vhdx", blob(64 * 1024), recent)
    _write(wib / "Catalog" / "GlobalCatalog", blob(512), recent)

    # Macrium + Veeam
    _write(root / "Macrium" / "1A2B3C-00-00.mrimg", blob(32 * 1024), recent)
    _write(root / "Veeam" / "Job1" / "Job1.vbm", blob(256), recent)
    _write(root / "Veeam" / "Job1" / "Job1D2026-12-01T020000.vbk", blob(16 * 1024), recent)
    _write(root / "Veeam" / "Job1" / "Job1D2026-12-02T020000.vib", blob(4 * 1024), recent)

    # Plain mirror + matching source (same bytes, same mtimes, like robocopy /MIR)
    mirror = root / "Mirror" / "Photos"
    source = root.parent / (root.name + "-source") / "Photos"
    for i in range(12):
        data = blob(rng.randint(100, 5000))
        rel = Path(f"2026/album{i % 3}/img{i:03d}.jpg")
        _write(mirror / rel, data, recent - i * 60)
        _write(source / rel, data, recent - i * 60)

    # System folder that must be skipped
    (root / "System Volume Information").mkdir(parents=True, exist_ok=True)
    return {"root": root, "mirror": mirror, "source": source, "filehistory": fh}


def config_text(root: Path, source: Path | None = None, *, email: bool = False, check_extra: str = "", sets_extra: str = "") -> str:
    """A config.toml for the fake drive (email disabled unless asked)."""
    src_line = f"source = '{source}'" if source else ""
    email_block = (
        "enabled = true\nsender = 'sender@example.com'\nrecipient = 'me@example.com'\n"
        if email
        else "enabled = false\n"
    )
    return f"""
[drive]
root = '{root}'

[check]
sample_size = 50
sample_seed = 1234
{check_extra}

[email]
{email_block}

[[sets]]
name = "file-history"
path = "FileHistory"
format = "filehistory"
max_age_hours = 48

[[sets]]
name = "system-image"
path = "WindowsImageBackup"
format = "windows_image"
max_age_hours = 192
drop_threshold_pct = 0

[[sets]]
name = "macrium"
path = "Macrium"
max_age_hours = 192

[[sets]]
name = "veeam"
path = "Veeam"
max_age_hours = 48

[[sets]]
name = "photos"
path = 'Mirror\\Photos'
format = "mirror"
max_age_hours = 48
{src_line}
{sets_extra}
"""


def snapshot(root: Path) -> dict[str, tuple[int, int, str]]:
    """Map relative path -> (size, mtime_ns, sha256) for every file under root."""
    snap = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = Path(dirpath) / name
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def make_read_only(root: Path) -> None:
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            os.chmod(Path(dirpath) / name, stat.S_IREAD)


def make_writable(root: Path) -> None:
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            os.chmod(Path(dirpath) / name, stat.S_IREAD | stat.S_IWRITE)
