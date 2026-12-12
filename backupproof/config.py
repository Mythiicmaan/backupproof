"""Load and validate ``config.toml``."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path, PureWindowsPath

KNOWN_FORMATS = ("filehistory", "windows_image", "macrium", "veeam", "mirror", "empty", "unknown")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
EMAIL_SECURITY = ("starttls", "ssl")


class ConfigError(ValueError):
    """The configuration file is missing or invalid."""


@dataclass
class DriveConfig:
    letter: str | None = "H:"
    label: str | None = None
    serial: str | None = None
    root: str | None = None  # explicit root folder (demos/tests); overrides letter lookup


@dataclass
class CheckConfig:
    sample_size: int = 50
    sample_budget_seconds: float = 600.0
    drop_threshold_pct: float = 20.0
    copy_max_mb: int = 4096
    catch_up_hours: float = 20.0
    realert_hours: float = 72.0
    summary_weekday: str = "sunday"  # or "never"
    sample_seed: int | None = None


@dataclass
class EmailConfig:
    enabled: bool = True
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    security: str = "starttls"
    sender: str = ""
    recipient: str = ""
    keyring_service: str = "homeapps-smtp"
    timeout_seconds: float = 30.0


@dataclass
class SetConfig:
    name: str
    path: str  # relative to the drive root ("" = whole drive)
    max_age_hours: float
    source: str | None = None
    format: str | None = None
    sample_size: int | None = None
    drop_threshold_pct: float | None = None


@dataclass
class Config:
    drive: DriveConfig = field(default_factory=DriveConfig)
    check: CheckConfig = field(default_factory=CheckConfig)
    email: EmailConfig = field(default_factory=EmailConfig)
    sets: list[SetConfig] = field(default_factory=list)
    source_file: Path | None = None

    def sample_size_for(self, s: SetConfig) -> int:
        return self.check.sample_size if s.sample_size is None else s.sample_size

    def drop_threshold_for(self, s: SetConfig) -> float:
        return self.check.drop_threshold_pct if s.drop_threshold_pct is None else s.drop_threshold_pct


_LETTER_RE = re.compile(r"^[A-Za-z]:?\\?$")
_SERIAL_RE = re.compile(r"^[0-9A-Fa-f]{4}-?[0-9A-Fa-f]{4}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")


def normalize_letter(letter: str) -> str:
    """'h', 'H:', 'H:\\' -> 'H:'."""
    letter = letter.strip()
    if not _LETTER_RE.match(letter):
        raise ConfigError(f"[drive] letter must look like 'H:', got {letter!r}")
    return letter[0].upper() + ":"


def normalize_serial(serial: str) -> str:
    """'abcd1234' / 'ABCD-1234' -> 'ABCD-1234'."""
    s = serial.strip()
    if not _SERIAL_RE.match(s):
        raise ConfigError(f"[drive] serial must look like 'ABCD-1234', got {serial!r}")
    s = s.replace("-", "").upper()
    return f"{s[:4]}-{s[4:]}"


def relative_set_path(raw: str) -> str:
    """Normalise a set path to a path relative to the drive root.

    ``"H:\\FileHistory"`` and ``"FileHistory"`` both become ``"FileHistory"``, so a drive that
    comes back under another letter still works. ``".."`` and UNC paths are rejected.
    """
    p = PureWindowsPath(raw.strip().replace("/", "\\"))
    if p.drive.startswith("\\\\"):
        raise ConfigError(f"set path {raw!r}: UNC paths are not supported; use a path on the drive")
    parts = [part for part in p.parts if part not in (p.anchor, p.drive, "\\", ".")]
    if any(part == ".." for part in parts):
        raise ConfigError(f"set path {raw!r} must not contain '..'")
    return "\\".join(parts)


def _check_keys(section: str, data: dict, cls) -> None:
    allowed = {f.name for f in fields(cls)}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(
            f"[{section}] has unknown key(s): {', '.join(unknown)}. Allowed: {', '.join(sorted(allowed))}"
        )


def _num(section: str, key: str, value, *, minimum: float = 0, integer: bool = False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"[{section}] {key} must be a number, got {value!r}")
    if integer and not isinstance(value, int):
        raise ConfigError(f"[{section}] {key} must be a whole number, got {value!r}")
    if value < minimum:
        raise ConfigError(f"[{section}] {key} must be >= {minimum}, got {value!r}")
    return value


def _str(section: str, key: str, value, *, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"[{section}] {key} must be a string, got {value!r}")
    if not allow_empty and not value.strip():
        raise ConfigError(f"[{section}] {key} must not be empty")
    return value


def _parse_drive(data: dict) -> DriveConfig:
    _check_keys("drive", data, DriveConfig)
    cfg = DriveConfig()
    if "letter" in data:
        cfg.letter = normalize_letter(_str("drive", "letter", data["letter"])) if data["letter"] else None
    if data.get("label"):
        cfg.label = _str("drive", "label", data["label"]).strip()
    if data.get("serial"):
        cfg.serial = normalize_serial(_str("drive", "serial", data["serial"]))
    if data.get("root"):
        cfg.root = _str("drive", "root", data["root"])
    if not (cfg.letter or cfg.root or cfg.label or cfg.serial):
        raise ConfigError("[drive] needs at least one of letter, label, serial or root")
    return cfg


def _parse_check(data: dict) -> CheckConfig:
    _check_keys("check", data, CheckConfig)
    cfg = CheckConfig()
    if "sample_size" in data:
        cfg.sample_size = _num("check", "sample_size", data["sample_size"], integer=True)
    if "sample_budget_seconds" in data:
        cfg.sample_budget_seconds = float(_num("check", "sample_budget_seconds", data["sample_budget_seconds"]))
    if "drop_threshold_pct" in data:
        cfg.drop_threshold_pct = float(_num("check", "drop_threshold_pct", data["drop_threshold_pct"]))
        if cfg.drop_threshold_pct > 100:
            raise ConfigError("[check] drop_threshold_pct must be between 0 and 100")
    if "copy_max_mb" in data:
        cfg.copy_max_mb = _num("check", "copy_max_mb", data["copy_max_mb"], integer=True)
    if "catch_up_hours" in data:
        cfg.catch_up_hours = float(_num("check", "catch_up_hours", data["catch_up_hours"]))
    if "realert_hours" in data:
        cfg.realert_hours = float(_num("check", "realert_hours", data["realert_hours"]))
    if "summary_weekday" in data:
        day = _str("check", "summary_weekday", data["summary_weekday"]).strip().lower()
        if day not in WEEKDAYS + ("never",):
            raise ConfigError(f"[check] summary_weekday must be a weekday name or 'never', got {day!r}")
        cfg.summary_weekday = day
    if "sample_seed" in data:
        cfg.sample_seed = _num("check", "sample_seed", data["sample_seed"], integer=True)
    return cfg


def _parse_email(data: dict) -> EmailConfig:
    _check_keys("email", data, EmailConfig)
    cfg = EmailConfig()
    if "enabled" in data:
        if not isinstance(data["enabled"], bool):
            raise ConfigError("[email] enabled must be true or false")
        cfg.enabled = data["enabled"]
    for key in ("smtp_host", "sender", "recipient", "keyring_service"):
        if key in data:
            setattr(cfg, key, _str("email", key, data[key]).strip())
    if "smtp_port" in data:
        cfg.smtp_port = _num("email", "smtp_port", data["smtp_port"], minimum=1, integer=True)
    if "security" in data:
        sec = _str("email", "security", data["security"]).strip().lower()
        if sec not in EMAIL_SECURITY:
            raise ConfigError(f"[email] security must be one of {EMAIL_SECURITY}, got {sec!r}")
        cfg.security = sec
    if "timeout_seconds" in data:
        cfg.timeout_seconds = float(_num("email", "timeout_seconds", data["timeout_seconds"], minimum=1))
    if cfg.enabled:
        for key in ("smtp_host", "sender", "recipient", "keyring_service"):
            if not getattr(cfg, key):
                raise ConfigError(f"[email] {key} is required when email is enabled (or set enabled = false)")
    return cfg


def _parse_set(index: int, data: dict) -> SetConfig:
    where = f"sets #{index + 1}"
    if not isinstance(data, dict):
        raise ConfigError(f"[[sets]] entry {index + 1} must be a table")
    _check_keys(where, data, SetConfig)
    for key in ("name", "path", "max_age_hours"):
        if key not in data:
            raise ConfigError(f"[{where}] is missing required key {key!r}")
    name = _str(where, "name", data["name"], allow_empty=False).strip()
    if not _NAME_RE.match(name):
        raise ConfigError(f"[{where}] name {name!r} may only use letters, digits, space, '.', '_' and '-'")
    s = SetConfig(
        name=name,
        path=relative_set_path(_str(where, "path", data["path"])),
        max_age_hours=float(_num(where, "max_age_hours", data["max_age_hours"], minimum=0.01)),
    )
    if data.get("source"):
        s.source = _str(where, "source", data["source"]).strip()
    if data.get("format"):
        fmt = _str(where, "format", data["format"]).strip().lower()
        if fmt not in KNOWN_FORMATS:
            raise ConfigError(f"[{where}] format must be one of {KNOWN_FORMATS}, got {fmt!r}")
        s.format = fmt
    if "sample_size" in data:
        s.sample_size = _num(where, "sample_size", data["sample_size"], integer=True)
    if "drop_threshold_pct" in data:
        s.drop_threshold_pct = float(_num(where, "drop_threshold_pct", data["drop_threshold_pct"]))
    return s


def parse_config(data: dict, source_file: Path | None = None) -> Config:
    allowed = {"drive", "check", "email", "sets"}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(f"unknown top-level section(s): {', '.join(unknown)}")
    cfg = Config(
        drive=_parse_drive(data.get("drive", {})),
        check=_parse_check(data.get("check", {})),
        email=_parse_email(data.get("email", {})),
        source_file=source_file,
    )
    raw_sets = data.get("sets", [])
    if not isinstance(raw_sets, list) or not raw_sets:
        raise ConfigError("config needs at least one [[sets]] entry (run `backupproof discover`)")
    cfg.sets = [_parse_set(i, s) for i, s in enumerate(raw_sets)]
    names = [s.name.lower() for s in cfg.sets]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        raise ConfigError(f"duplicate set name(s): {', '.join(dupes)}")
    return cfg


def decode_text(raw: bytes) -> str:
    """Decode config text: UTF-8 with or without BOM, or UTF-16 with BOM (PowerShell 5.1 '>')."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def load_config(path: Path) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(
            f"config file not found: {path}. Create it with `backupproof discover --output \"{path}\"` "
            "or copy config.example.toml from the repo."
        )
    try:
        text = decode_text(path.read_bytes())
        data = tomllib.loads(text)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: not valid TOML: {exc}") from exc
    return parse_config(data, source_file=path)
