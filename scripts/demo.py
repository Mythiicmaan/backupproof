"""Demo on fake data: build a fake backup drive in a temp folder, then run discover, check and report.

Run from the repo root:  .venv\\Scripts\\python -m scripts.demo
Nothing outside a fresh temp folder is read or written; the folder is deleted at the end
(pass --keep to keep it). Paths in the output are shown relative to that folder (as X:\\).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from tests.fakedrive import config_text, make_fake_drive  # noqa: E402


def run(args: list[str], env: dict, base: Path) -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "backupproof", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    text = (proc.stdout + proc.stderr).replace(str(base) + "\\", "X:\\").replace(str(base), "X:")
    print(f"> backupproof {' '.join(a.replace(str(base), 'X:') for a in args)}   (exit {proc.returncode})")
    print(text.rstrip())
    print()
    return proc.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    args = ap.parse_args()
    base = Path(tempfile.mkdtemp(prefix="backupproof-demo-"))
    try:
        d = make_fake_drive(base / "FakeDrive")
        env = dict(os.environ, BACKUPPROOF_HOME=str(base / "appdata"), TEMP=str(base / "tmp"), TMP=str(base / "tmp"))
        (base / "tmp").mkdir()
        cfg = base / "config.toml"
        cfg.write_text(config_text(d["root"], d["source"]), encoding="utf-8")
        run(["discover", "--root", str(d["root"])], env, base)
        run(["--config", str(cfg), "check", "--no-email"], env, base)
        # simulate silent corruption of one mirrored photo (same size + mtime as the source)
        victim = sorted(d["mirror"].rglob("*.jpg"))[0]
        st = victim.stat()
        data = bytearray(victim.read_bytes())
        data[0] ^= 0xFF
        victim.write_bytes(bytes(data))
        os.utime(victim, ns=(st.st_atime_ns, st.st_mtime_ns))
        print("# (demo) flipped one byte in a mirrored photo; mtime unchanged\n")
        run(["--config", str(cfg), "check", "--no-email", "--set", "photos"], env, base)
        run(["report"], env, base)
    finally:
        if args.keep:
            print(f"kept {base}")
        else:
            shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
