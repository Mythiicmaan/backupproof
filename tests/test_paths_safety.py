from pathlib import Path

import pytest

from backupproof import paths
from backupproof.safety import UnsafeWriteError, ensure_outside, is_within


def test_app_dir_override(isolated_env):
    assert paths.app_dir() == isolated_env["home"]
    assert paths.db_path().parent == isolated_env["home"]
    assert paths.config_path().name == "config.toml"


def test_app_dir_from_localappdata(monkeypatch, tmp_path):
    monkeypatch.delenv("BACKUPPROOF_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    assert paths.app_dir() == tmp_path / "lad" / "BackupProof"


def test_temp_base_follows_environment(isolated_env):
    assert paths.temp_base() == isolated_env["temp"]


def test_is_within_case_insensitive(tmp_path):
    root = tmp_path / "Drive"
    assert is_within(root / "a" / "b", root)
    assert is_within(str(root).upper(), str(root).lower()) == (Path("A") == Path("a"))
    assert is_within(root, root)
    assert not is_within(tmp_path / "Drive2", root)  # prefix but not a child
    assert not is_within(tmp_path, root)


def test_ensure_outside(tmp_path):
    root = tmp_path / "Drive"
    with pytest.raises(UnsafeWriteError, match="never writes"):
        ensure_outside(root / "x.db", root, "database")
    assert ensure_outside(tmp_path / "elsewhere.db", root) == tmp_path / "elsewhere.db"
    assert ensure_outside(tmp_path / "x", None) == tmp_path / "x"
