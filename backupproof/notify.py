"""Email: immediate alert on FAIL (deduplicated) and a weekly summary.

The SMTP password comes from Windows Credential Manager via
``keyring.get_password(keyring_service, sender)``. It is never logged or stored.
When ``[email] enabled = false`` keyring is never imported or called.
"""

from __future__ import annotations

import html
import logging
import smtplib
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from backupproof.check import RunOutcome, human_hours
from backupproof.config import WEEKDAYS, Config, EmailConfig
from backupproof.db import Store
from backupproof.logsetup import register_secret
from backupproof.report import format_outcome, format_report

log = logging.getLogger(__name__)


class EmailError(RuntimeError):
    """Email could not be sent (message never contains the password)."""


# ----------------------------------------------------------------------------- sending


def get_password(email_cfg: EmailConfig) -> str:
    import keyring  # imported lazily: never touched when email is disabled

    try:
        password = keyring.get_password(email_cfg.keyring_service, email_cfg.sender)
    except Exception as exc:  # keyring backend errors
        raise EmailError(f"keyring lookup failed ({type(exc).__name__}: {exc})") from None
    if not password:
        raise EmailError(
            f"no password in Windows Credential Manager for service {email_cfg.keyring_service!r} "
            f"and user {email_cfg.sender!r}; see README HUMAN-STEPS (keyring set)"
        )
    register_secret(password)
    return password


def build_message(email_cfg: EmailConfig, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = email_cfg.sender
    msg["To"] = email_cfg.recipient
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="backupproof.invalid")  # no hostname in headers
    msg.set_content(body)
    # HTML alternative in a fixed-width font so the report tables line up in Gmail and phones.
    msg.add_alternative(to_html(body), subtype="html")
    return msg


def to_html(body: str) -> str:
    pre_style = (
        "font-family: Consolas, Menlo, 'Courier New', monospace; font-size: 13px; "
        "line-height: 1.4; white-space: pre; margin: 0;"
    )
    return (
        "<!DOCTYPE html><html><body>"
        f'<pre style="{pre_style}">{html.escape(body)}</pre>'
        "</body></html>"
    )


def send_email(email_cfg: EmailConfig, subject: str, body: str) -> None:
    if not email_cfg.enabled:
        raise EmailError("email is disabled in config.toml")
    password = get_password(email_cfg)
    msg = build_message(email_cfg, subject, body)
    context = ssl.create_default_context()
    try:
        if email_cfg.security == "ssl":
            with smtplib.SMTP_SSL(
                email_cfg.smtp_host, email_cfg.smtp_port, timeout=email_cfg.timeout_seconds, context=context
            ) as smtp:
                smtp.login(email_cfg.sender, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(email_cfg.smtp_host, email_cfg.smtp_port, timeout=email_cfg.timeout_seconds) as smtp:
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
                smtp.login(email_cfg.sender, password)
                smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError(
            f"SMTP login rejected (code {exc.smtp_code}); check the app password and 2-Step Verification "
            "(README troubleshooting)"
        ) from None
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailError(f"SMTP send failed: {type(exc).__name__}: {exc}") from None
    log.info("email sent: %s", subject)


# ----------------------------------------------------------------------------- alerts


def alert_signature(outcome: RunOutcome) -> str:
    return "|".join(sorted({f"{name or '*'}:{p.code}" for name, p in outcome.failures}))


def should_alert(store: Store, outcome: RunOutcome, signature: str, now: float, realert_hours: float) -> bool:
    last = store.last_notification("alert", ok=True)
    if last is None or last["signature"] != signature:
        return True
    previous = store.run_before(outcome.run_id) if outcome.run_id is not None else None
    if previous is not None and previous["status"] != "FAIL":
        return True  # problems went away and came back: a new incident
    return now - last["sent_at"] >= realert_hours * 3600


def build_alert(outcome: RunOutcome, cfg: Config) -> tuple[str, str]:
    failures = outcome.failures
    if any(p.code in ("drive_missing", "drive_mismatch") for _, p in failures):
        subject = "[BackupProof] FAIL: backup drive not available"
    else:
        sets = {n for n, _ in failures if n}
        subject = f"[BackupProof] FAIL: {len(failures)} problem(s) in {len(sets)} backup set(s)"
    body = "\n".join(
        [
            "BackupProof found problems with your backups.",
            "",
            format_outcome(outcome),
            "",
            f"Identical alerts are repeated at most every {cfg.check.realert_hours:g} h while nothing changes.",
            "Run `backupproof report` on the PC for details.",
        ]
    )
    return subject, body


# ----------------------------------------------------------------------------- summary


def summary_due(store: Store, cfg: Config, now: float) -> bool:
    day = cfg.check.summary_weekday
    if day == "never":
        return False
    target = WEEKDAYS.index(day)
    local = datetime.fromtimestamp(now)
    days_back = (local.weekday() - target) % 7
    last_due = (local - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
    last = store.last_notification("summary", ok=True)
    if last is None:
        return days_back == 0
    return last["sent_at"] < last_due.timestamp()


def build_summary(store: Store, cfg: Config, now: float) -> tuple[str, str]:
    last = store.last_completed_run()
    recent = store.runs_since(now - 7 * 86400)
    if last is None or not recent:
        headline = "NO CHECKS RAN this week"
    else:
        headline = last["status"]
        age_h = (now - last["finished_at"]) / 3600
        if age_h > 26:
            headline += f" (last check {human_hours(age_h)} ago)"
    subject = f"[BackupProof] Weekly summary: {headline}"
    body = "\n".join(
        [
            "BackupProof weekly summary.",
            "",
            format_report(store, now, days=7),
            "",
            "You only get other emails from BackupProof when something fails.",
        ]
    )
    return subject, body


def _send_and_record(cfg: Config, store: Store, kind: str, subject: str, body: str, now: float, signature: str | None = None) -> str:
    try:
        send_email(cfg.email, subject, body)
    except EmailError as exc:
        store.record_notification(kind, now, ok=False, signature=signature, subject=subject, error=str(exc))
        log.error("%s email failed: %s", kind, exc)
        return f"{kind} email FAILED: {exc}"
    store.record_notification(kind, now, ok=True, signature=signature, subject=subject)
    return f"{kind} email sent to {cfg.email.recipient}"


def after_check(cfg: Config, store: Store, outcome: RunOutcome, now: float) -> list[str]:
    """Send an alert if the run found failures (deduplicated) and the weekly summary if due."""
    notes: list[str] = []
    if not cfg.email.enabled:
        if outcome.failures:
            notes.append("email is disabled: no alert sent")
        return notes
    if outcome.failures:
        signature = alert_signature(outcome)
        if should_alert(store, outcome, signature, now, cfg.check.realert_hours):
            subject, body = build_alert(outcome, cfg)
            notes.append(_send_and_record(cfg, store, "alert", subject, body, now, signature))
        else:
            notes.append(f"alert not repeated: same problems already emailed within {cfg.check.realert_hours:g} h")
    if summary_due(store, cfg, now):
        subject, body = build_summary(store, cfg, now)
        notes.append(_send_and_record(cfg, store, "summary", subject, body, now))
    return notes


def send_summary_now(cfg: Config, store: Store, now: float) -> str:
    subject, body = build_summary(store, cfg, now)
    return _send_and_record(cfg, store, "summary", subject, body, now)
