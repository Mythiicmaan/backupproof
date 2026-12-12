"""Shared fixtures. Tests only ever touch pytest temp dirs (fake drive, fake app data, fake temp)."""

from __future__ import annotations

import tempfile

import pytest


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Point app data and %TEMP% at per-test temp dirs, so nothing real is ever touched."""
    home = tmp_path / "appdata"
    temp = tmp_path / "systemp"
    temp.mkdir()
    monkeypatch.setenv("BACKUPPROOF_HOME", str(home))
    monkeypatch.setenv("TEMP", str(temp))
    monkeypatch.setenv("TMP", str(temp))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    return {"home": home, "temp": temp}
