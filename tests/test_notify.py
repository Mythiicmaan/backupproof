"""Email alerts and weekly summary with a fake SMTP server and a fake keyring. Nothing is sent."""

import logging
import smtplib
import sys
import time
import tomllib
import types
from datetime import datetime, timedelta

import pytest

from backupproof import cli, notify, paths
from backupproof.app import perform_check
from backupproof.config import parse_config
from backupproof.db import Store
from tests.fakedrive import config_text, make_fake_drive

PASSWORD = "fake-app-pass-1234"


class FakeSMTP:
    instances: list["FakeSMTP"] = []
    fail_login = False

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.calls = []
        self.msg = None
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append("quit")

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        assert context is not None
        self.calls.append("starttls")

    def login(self, user, password):
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
        self.calls.append(("login", user, password))

    def send_message(self, msg):
        self.calls.append("send")
        self.msg = msg


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_login = False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


@pytest.fixture
def fake_keyring(monkeypatch):
    calls = []
    store = {("homeapps-smtp", "sender@example.com"): PASSWORD}

    def get_password(service, user):
        calls.append((service, user))
        return store.get((service, user))

    mod = types.SimpleNamespace(get_password=get_password, calls=calls, store=store)
    monkeypatch.setitem(sys.modules, "keyring", mod)
    return mod


def cfg_for(root, email=True, check_extra="summary_weekday = 'never'"):
    return parse_config(tomllib.loads(config_text(root, email=email, check_extra=check_extra)))


def sent(smtp_cls):
    return [i for i in smtp_cls.instances if "send" in i.calls]


# ----------------------------------------------------------------------------- disabled


def test_disabled_email_never_touches_keyring(tmp_path, monkeypatch, smtp):
    monkeypatch.setitem(sys.modules, "keyring", None)  # any `import keyring` would raise
    cfg = cfg_for(tmp_path / "unplugged", email=False, check_extra="summary_weekday = 'sunday'")
    out = perform_check(cfg)  # send_email=True by default; drive missing -> FAIL
    assert out.status == "FAIL"
    assert "email is disabled: no alert sent" in out.notes
    assert smtp.instances == []


# ----------------------------------------------------------------------------- alerts


def test_alert_uses_starttls_and_keyring_password(tmp_path, smtp, fake_keyring):
    cfg = cfg_for(tmp_path / "unplugged")
    out = perform_check(cfg)
    assert fake_keyring.calls == [("homeapps-smtp", "sender@example.com")]
    (conn,) = sent(smtp)
    assert (conn.host, conn.port) == ("smtp.gmail.com", 587)
    assert conn.calls == ["ehlo", "starttls", "ehlo", ("login", "sender@example.com", PASSWORD), "send", "quit"]
    assert conn.msg["To"] == "me@example.com" and conn.msg["From"] == "sender@example.com"
    assert "backup drive not available" in conn.msg["Subject"]
    assert "drive_missing" in conn.msg.get_body(preferencelist=("plain",)).get_content()
    assert "backupproof.invalid" in conn.msg["Message-ID"]
    assert any("alert email sent" in n for n in out.notes)
    with Store(paths.db_path()) as store:
        assert store.last_notification("alert")["ok"] == 1


def test_email_has_plain_and_fixed_width_html_parts():
    from backupproof.config import EmailConfig

    cfg = EmailConfig(sender="sender@example.com", recipient="me@example.com")
    body = "SET    STATUS\n-----  ------\nphotos <FAIL> & more"
    msg = notify.build_message(cfg, "subject", body)
    assert msg.get_content_type() == "multipart/alternative"
    plain = msg.get_body(preferencelist=("plain",)).get_content()
    html_part = msg.get_body(preferencelist=("html",)).get_content()
    assert plain.strip() == body
    assert "<pre" in html_part and "monospace" in html_part
    assert "photos &lt;FAIL&gt; &amp; more" in html_part  # escaped, table spacing preserved
    assert "SET    STATUS" in html_part


def test_ssl_mode(tmp_path, smtp, fake_keyring):
    cfg = cfg_for(tmp_path / "unplugged")
    cfg.email.security, cfg.email.smtp_port = "ssl", 465
    perform_check(cfg)
    (conn,) = sent(smtp)
    assert conn.port == 465 and "starttls" not in conn.calls


def test_alert_dedupe_and_realert(tmp_path, smtp, fake_keyring):
    cfg = cfg_for(tmp_path / "unplugged")
    t0 = time.time()
    perform_check(cfg, now=t0)
    second = perform_check(cfg, now=t0 + 3600)
    assert len(sent(smtp)) == 1
    assert any("not repeated" in n for n in second.notes)
    perform_check(cfg, now=t0 + 73 * 3600)  # realert_hours = 72
    assert len(sent(smtp)) == 2


def test_new_incident_alerts_again(tmp_path, smtp, fake_keyring):
    d = make_fake_drive(tmp_path / "drive")
    good = cfg_for(d["root"])
    bad = cfg_for(tmp_path / "unplugged")
    t0 = time.time()
    perform_check(bad, now=t0)
    assert perform_check(good, now=t0 + 60).status == "OK"  # problem resolved
    perform_check(bad, now=t0 + 120)  # same signature, but a new incident
    assert len(sent(smtp)) == 2


def test_changed_problems_alert_again(tmp_path, smtp, fake_keyring):
    d = make_fake_drive(tmp_path / "drive")
    cfg = cfg_for(d["root"])
    t0 = time.time()
    perform_check(cfg, now=t0 + 5 * 86400)  # stale sets
    perform_check(cfg, now=t0 + 10 * 86400)  # more sets stale -> different signature
    assert len(sent(smtp)) == 2


def test_send_failure_is_recorded_and_retried(tmp_path, smtp, fake_keyring):
    cfg = cfg_for(tmp_path / "unplugged")
    smtp.fail_login = True
    out = perform_check(cfg)
    assert any("FAILED" in n and "app password" in n for n in out.notes)
    with Store(paths.db_path()) as store:
        row = store.last_notification("alert", ok=False)
        assert row is not None and PASSWORD not in (row["error"] or "")
    smtp.fail_login = False
    perform_check(cfg, now=time.time() + 60)
    assert len(sent(smtp)) == 1


def test_missing_keyring_entry_is_explained(tmp_path, smtp, fake_keyring):
    fake_keyring.store.clear()
    out = perform_check(cfg_for(tmp_path / "unplugged"))
    assert any("HUMAN-STEPS" in n for n in out.notes)
    assert sent(smtp) == []


def test_password_never_logged(tmp_path, smtp, fake_keyring):
    from backupproof.logsetup import setup_logging

    setup_logging(console=False, log_file=paths.log_dir() / "backupproof.log")
    perform_check(cfg_for(tmp_path / "unplugged"))
    logging.getLogger("backupproof.test").info("accidental %s", PASSWORD)  # even if someone tries
    from backupproof.logsetup import close_logging

    close_logging()
    text = (paths.log_dir() / "backupproof.log").read_text(encoding="utf-8")
    assert "email sent" in text
    assert PASSWORD not in text and "accidental ***" in text


# ----------------------------------------------------------------------------- summary


def local_ts(y, m, d, hh=2, mm=0):
    return datetime(y, m, d, hh, mm).timestamp()


def next_weekday(target: int, hour: int = 2) -> float:
    today = datetime.now().replace(hour=hour, minute=0, second=0, microsecond=0)
    return (today + timedelta(days=(target - today.weekday()) % 7)).timestamp()


def test_summary_due_logic():
    cfg = parse_config({"email": {"enabled": False}, "sets": [{"name": "s", "path": "", "max_age_hours": 1}]})
    with Store(paths.db_path()) as store:
        sunday = local_ts(2026, 12, 13)  # a Sunday
        assert datetime.fromtimestamp(sunday).weekday() == 6
        assert notify.summary_due(store, cfg, sunday)
        assert not notify.summary_due(store, cfg, sunday + 3 * 86400)  # first-ever run on a Wednesday
        store.record_notification("summary", sunday, ok=True)
        assert not notify.summary_due(store, cfg, sunday + 12 * 3600)
        assert not notify.summary_due(store, cfg, sunday + 86400)
        assert notify.summary_due(store, cfg, sunday + 7 * 86400)
        assert notify.summary_due(store, cfg, sunday + 8 * 86400)  # missed Sunday -> Monday catches up
        store.record_notification("summary", sunday + 7 * 86400, ok=False)  # failure does not count
        assert notify.summary_due(store, cfg, sunday + 7 * 86400 + 60)
        cfg.check.summary_weekday = "never"
        assert not notify.summary_due(store, cfg, sunday + 7 * 86400)


def test_weekly_summary_sent_on_sunday_run(tmp_path, smtp, fake_keyring):
    sunday = next_weekday(6)  # a Sunday 02:00, today or later this week
    d = make_fake_drive(tmp_path / "drive", now=sunday)  # files are fresh relative to that Sunday
    cfg = cfg_for(d["root"], check_extra="summary_weekday = 'sunday'")
    out = perform_check(cfg, now=sunday)
    subjects = [c.msg["Subject"] for c in sent(smtp)]
    assert any(s.startswith("[BackupProof] Weekly summary:") for s in subjects), (subjects, out.notes)
    assert not any("FAIL" in s and "Weekly" not in s for s in subjects)


def test_cli_report_weekly_and_send(tmp_path, smtp, fake_keyring, capsys):
    d = make_fake_drive(tmp_path / "drive")
    p = tmp_path / "config.toml"
    p.write_text(config_text(d["root"], email=True, check_extra="summary_weekday = 'never'"), encoding="utf-8")
    assert cli.main(["--config", str(p), "check"]) == 0
    capsys.readouterr()
    assert cli.main(["--config", str(p), "report", "--weekly"]) == 0
    assert "Subject: [BackupProof] Weekly summary: OK" in capsys.readouterr().out
    assert cli.main(["--config", str(p), "report", "--send"]) == 0
    assert "summary email sent" in capsys.readouterr().out
    assert len(sent(smtp)) == 1


def test_real_keyring_imports_on_this_python():
    """keyring (pure-Python wheel) imports on this interpreter; no credentials are read."""
    import importlib

    kr = importlib.import_module("keyring")
    assert hasattr(kr, "get_password")
    if sys.platform == "win32":
        importlib.import_module("keyring.backends.Windows")
