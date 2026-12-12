"""Logging to %LOCALAPPDATA%\\BackupProof\\logs with secret redaction."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRETS: set[str] = set()


def register_secret(value: str | None) -> None:
    """Make sure ``value`` never appears in any log record."""
    if value and len(value) >= 4:
        _SECRETS.add(value)


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if _SECRETS:
            msg = record.getMessage()
            redacted = msg
            for secret in _SECRETS:
                redacted = redacted.replace(secret, "***")
            if redacted != msg:
                record.msg, record.args = redacted, None
        return True


def setup_logging(*, verbose: bool = False, console: bool = True, log_file: Path | None = None) -> None:
    logger = logging.getLogger("backupproof")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    redact = RedactSecrets()
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(redact)
        logger.addHandler(fh)
    if console and sys.stderr is not None:
        ch = logging.StreamHandler(sys.stderr)
        ch.setLevel(logging.DEBUG if verbose else logging.WARNING)
        ch.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
        ch.addFilter(redact)
        logger.addHandler(ch)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())


def close_logging() -> None:
    logger = logging.getLogger("backupproof")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
