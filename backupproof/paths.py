"""Runtime locations. Everything is resolved from the environment at runtime.

App data (config, SQLite DB, logs, lock) lives in ``%LOCALAPPDATA%\\BackupProof``. The
``BACKUPPROOF_HOME`` environment variable overrides it (used by tests and demos so they never
touch the real app data folder).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

APP_NAME = "BackupProof"
ENV_HOME = "BACKUPPROOF_HOME"


def app_dir() -> Path:
    override = os.environ.get(ENV_HOME)
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / APP_NAME
    # Fallback for unusual environments: derive from the current user's profile at runtime.
    return Path.home() / "AppData" / "Local" / APP_NAME


def config_path() -> Path:
    return app_dir() / "config.toml"


def db_path() -> Path:
    return app_dir() / "backupproof.db"


def log_dir() -> Path:
    return app_dir() / "logs"


def lock_path() -> Path:
    return app_dir() / "backupproof.lock"


def status_path() -> Path:
    return app_dir() / "status.json"


def temp_base() -> Path:
    """The system temp folder (``%TEMP%``), resolved at runtime."""
    return Path(tempfile.gettempdir())
