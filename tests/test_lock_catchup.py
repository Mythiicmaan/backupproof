import time
import tomllib

import pytest

from backupproof import cli, paths
from backupproof.app import perform_check
from backupproof.config import parse_config
from backupproof.lock import AlreadyRunning, InstanceLock
from tests.fakedrive import config_text, make_fake_drive


def test_second_lock_fails_and_release_allows_again(tmp_path):
    lock_file = tmp_path / "x.lock"
    with InstanceLock(lock_file):
        with pytest.raises(AlreadyRunning):
            InstanceLock(lock_file).acquire()
    with InstanceLock(lock_file):
        pass


@pytest.fixture
def setup(tmp_path):
    d = make_fake_drive(tmp_path / "drive")
    text = config_text(d["root"])
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    return parse_config(tomllib.loads(text)), p


def test_check_refuses_while_locked(setup, capsys):
    cfg, p = setup
    with InstanceLock(paths.lock_path()):
        with pytest.raises(AlreadyRunning):
            perform_check(cfg, send_email=False)
        assert cli.main(["--config", str(p), "check", "--no-email"]) == 3
        assert cli.main(["--config", str(p), "check", "--no-email", "--task"]) == 0
    assert "busy" in capsys.readouterr().err


def test_catch_up_skips_after_recent_run(setup):
    cfg, _ = setup
    t0 = time.time()
    first = perform_check(cfg, send_email=False, now=t0)
    assert not first.skipped
    soon = perform_check(cfg, send_email=False, now=t0 + 3600, catch_up=True)
    assert soon.skipped and "catch-up not needed" in soon.skip_reason
    later = perform_check(cfg, send_email=False, now=t0 + 21 * 3600, catch_up=True)  # catch_up_hours = 20
    assert not later.skipped and later.run_id == 2


def test_catch_up_runs_when_no_history(setup, capsys):
    _, p = setup
    assert cli.main(["--config", str(p), "check", "--no-email", "--catch-up", "--task"]) == 0
    assert cli.main(["--config", str(p), "check", "--no-email", "--catch-up"]) == 0
    assert "Skipped: catch-up not needed" in capsys.readouterr().out
