import pytest

from backupproof.config import (
    ConfigError,
    load_config,
    normalize_letter,
    normalize_serial,
    parse_config,
    relative_set_path,
)

MINIMAL = """
[drive]
label = "BACKUPDRIVE"

[email]
sender = "sender@example.com"
recipient = "me@example.com"

[[sets]]
name = "file-history"
path = 'H:\\FileHistory'
max_age_hours = 48
"""


def write(tmp_path, text, encoding="utf-8"):
    p = tmp_path / "config.toml"
    p.write_bytes(text.encode(encoding))
    return p


def test_minimal_config_and_defaults(tmp_path):
    cfg = load_config(write(tmp_path, MINIMAL))
    assert cfg.drive.label == "BACKUPDRIVE"
    assert cfg.drive.letter == "H:"
    assert cfg.check.sample_size == 50
    assert cfg.check.sample_budget_seconds == 600
    assert cfg.check.drop_threshold_pct == 20
    assert cfg.email.enabled is True
    assert cfg.email.smtp_host == "smtp.gmail.com"
    assert cfg.email.smtp_port == 587
    assert cfg.email.keyring_service == "homeapps-smtp"
    assert cfg.sets[0].path == "FileHistory"  # drive letter stripped
    assert cfg.sample_size_for(cfg.sets[0]) == 50


def test_utf8_bom_and_utf16_are_accepted(tmp_path):
    assert load_config(write(tmp_path, "\ufeff" + MINIMAL)).sets[0].name == "file-history"
    assert load_config(write(tmp_path, MINIMAL, encoding="utf-16")).sets[0].name == "file-history"


def test_missing_file_has_helpful_message(tmp_path):
    with pytest.raises(ConfigError, match="discover"):
        load_config(tmp_path / "nope.toml")


def test_invalid_toml(tmp_path):
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(write(tmp_path, "[drive\nlabel="))


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d.pop("sets"), "at least one"),
        (lambda d: d["sets"][0].pop("max_age_hours"), "max_age_hours"),
        (lambda d: d["sets"][0].update(max_age_hours=-1), ">="),
        (lambda d: d["sets"][0].update(max_age_hour=5), "unknown key"),
        (lambda d: d["sets"][0].update(format="zip"), "format"),
        (lambda d: d["sets"].append(dict(d["sets"][0])), "duplicate"),
        (lambda d: d["check"].update(sample_size="many"), "number"),
        (lambda d: d["check"].update(summary_weekday="funday"), "weekday"),
        (lambda d: d["email"].update(sender=""), "sender is required"),
        (lambda d: d["email"].update(security="tls13"), "security"),
        (lambda d: d.update(extra={}), "top-level"),
        (lambda d: d["sets"][0].update(path="..\\escape"), "'..'"),
    ],
)
def test_validation_errors(mutate, message):
    data = {
        "drive": {"letter": "H:"},
        "check": {},
        "email": {"sender": "a@example.com", "recipient": "b@example.com"},
        "sets": [{"name": "s1", "path": "Mirror", "max_age_hours": 24}],
    }
    mutate(data)
    with pytest.raises(ConfigError, match=message):
        parse_config(data)


def test_email_disabled_needs_no_addresses():
    cfg = parse_config(
        {"email": {"enabled": False}, "sets": [{"name": "s", "path": "", "max_age_hours": 1}]}
    )
    assert cfg.email.enabled is False
    assert cfg.sets[0].path == ""


def test_per_set_overrides():
    cfg = parse_config(
        {
            "email": {"enabled": False},
            "sets": [{"name": "img", "path": "Images", "max_age_hours": 200, "sample_size": 3, "drop_threshold_pct": 0}],
        }
    )
    assert cfg.sample_size_for(cfg.sets[0]) == 3
    assert cfg.drop_threshold_for(cfg.sets[0]) == 0


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("FileHistory", "FileHistory"),
        ("H:\\FileHistory", "FileHistory"),
        ("H:/Backups/Mirror", "Backups\\Mirror"),
        ("\\Backups", "Backups"),
        ("", ""),
        (".", ""),
        ("H:\\", ""),
    ],
)
def test_relative_set_path(raw, expected):
    assert relative_set_path(raw) == expected


def test_unc_rejected():
    with pytest.raises(ConfigError, match="UNC"):
        relative_set_path("\\\\server\\share\\x")


def test_letter_and_serial_normalisation():
    assert normalize_letter("h") == "H:"
    assert normalize_letter("H:\\") == "H:"
    assert normalize_serial("abcd1234") == "ABCD-1234"
    with pytest.raises(ConfigError):
        normalize_letter("HH")
    with pytest.raises(ConfigError):
        normalize_serial("12345")


def test_example_config_in_repo_is_valid():
    from pathlib import Path

    example = Path(__file__).resolve().parents[1] / "config.example.toml"
    cfg = load_config(example)
    assert cfg.email.keyring_service == "homeapps-smtp"
    assert cfg.email.enabled is True
