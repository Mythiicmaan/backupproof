"""Smoke test: the real CLI as a subprocess against a fake drive, with timeouts.

subprocess.run() waits for each command and kills it on timeout, so no process is left running.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.fakedrive import DAY, make_fake_drive, snapshot

REPO = Path(__file__).resolve().parents[1]
TIMEOUT = 120


def cli(*args, env, exe=None):
    return subprocess.run(
        [exe or sys.executable, "-m", "backupproof", *map(str, args)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
    )


@pytest.fixture
def env(isolated_env):
    e = dict(os.environ)  # BACKUPPROOF_HOME / TEMP / TMP already point at pytest temp dirs
    e["PYTHONIOENCODING"] = "utf-8"
    return e


def test_cli_end_to_end_on_fake_drive(tmp_path, env, isolated_env):
    d = make_fake_drive(tmp_path / "FakeDrive")
    root = d["root"]
    cfg = tmp_path / "home" / "config.toml"

    r = cli("--help", env=env)
    assert r.returncode == 0 and "discover" in r.stdout

    r = cli("discover", "--root", root, "--output", cfg, env=env)
    assert r.returncode == 0, r.stderr
    text = cfg.read_text(encoding="utf-8").replace("enabled = true", "enabled = false")
    cfg.write_text(text, encoding="utf-8")

    before = snapshot(root)
    t0 = time.monotonic()
    r = cli("--config", cfg, "check", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ": OK" in r.stdout and "windowsimagebackup" in r.stdout
    assert time.monotonic() - t0 < TIMEOUT
    assert snapshot(root) == before, "check modified the fake drive"
    assert list(isolated_env["temp"].iterdir()) == [], "temp copies left behind"

    # make one set stale -> findings exit code 1, --task still 0
    old = time.time() - 30 * DAY
    for f in (root / "Veeam").rglob("*"):
        if f.is_file():
            os.utime(f, (old, old))
    r = cli("--config", cfg, "check", env=env)
    assert r.returncode == 1 and "stale" in r.stdout
    r = cli("--config", cfg, "check", "--task", env=env)
    assert r.returncode == 0

    r = cli("report", env=env)
    assert r.returncode == 0 and "veeam" in r.stdout and "Last 7 day(s): 3 run(s)" in r.stdout

    r = cli("--config", cfg, "check", "--catch-up", env=env)
    assert r.returncode == 0 and "Skipped" in r.stdout


def test_scheduled_task_command_line_with_pythonw(tmp_path, env, isolated_env):
    """The exact command the scheduled tasks run: pythonw -m backupproof check --task."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        pytest.skip("pythonw.exe not available")
    d = make_fake_drive(tmp_path / "FakeDrive")
    cfg = isolated_env["home"] / "config.toml"  # default config location under BACKUPPROOF_HOME
    cfg.parent.mkdir(parents=True, exist_ok=True)
    r = cli("discover", "--root", d["root"], "--output", cfg, env=env)
    assert r.returncode == 0
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("enabled = true", "enabled = false"), encoding="utf-8")
    r = cli("check", "--task", env=env, exe=str(pythonw))
    assert r.returncode == 0
    log = (isolated_env["home"] / "logs" / "backupproof.log").read_text(encoding="utf-8")
    assert "trigger=task" in log and "finished: OK" in log


def test_drive_missing_exits_1_quickly(tmp_path, env):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"[drive]\nroot = '{tmp_path / 'unplugged'}'\n[email]\nenabled = false\n"
        "[[sets]]\nname = 'x'\npath = 'X'\nmax_age_hours = 24\n",
        encoding="utf-8",
    )
    r = cli("--config", cfg, "check", env=env)
    assert r.returncode == 1 and "drive_missing" in r.stdout


def test_config_error_exits_2(tmp_path, env):
    r = cli("--config", tmp_path / "missing.toml", "check", env=env)
    assert r.returncode == 2 and "config error" in r.stderr
