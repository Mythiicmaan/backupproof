# DECISIONS

Judgment calls made while building BackupProof unattended. Newest entries at the bottom of
each section.

## Preflight (flagged facts, checked 2026-12-12 before PLAN.md)

### F1. Gmail app passwords need 2-Step Verification and still work over SMTP (smtp.gmail.com:587, STARTTLS)

Findings:
- Google's help article "Sign in with app passwords"
  (https://support.google.com/accounts/answer/185833) says you need 2-Step Verification to
  create an app password, and app passwords only work on accounts with 2SV turned on. Google
  itself calls them "not recommended" and says changing the account password revokes them.
- Several 2026 SMTP setup guides (e.g. https://developer.nylas.com/docs/cookbook/email/gmail-smtp-settings/,
  https://tomba.io/blog/gmail-smtp-setup, https://serversmtp.com/smtp-gmail-configuration/)
  agree that smtp.gmail.com still takes port 587 with STARTTLS and port 465 with implicit TLS,
  using an app password or OAuth 2.0. These are secondary sources.
- Google Workspace turned off "less secure apps" (plain account passwords) on 2025-03-14
  (https://support.google.com/a/answer/14114704). App passwords are the stated exception.
  A third-party page says Workspace accounts lost app passwords too. I could not confirm that
  on Google's own pages.

Verdict: probably still true for a personal Gmail account with 2SV. I can't test it end to end
(that needs your account), so it is a HUMAN-STEP: send a test summary with
`backupproof report --send`.

Design changes so BackupProof still works if F1 turns out false:
- `smtp_host`, `smtp_port` and `security` (`starttls` or `ssl`) can be changed, so any SMTP
  provider that takes a username and password works, not just Gmail.
- A failed email never stops a check. Results always go to SQLite and are shown by
  `backupproof report`. Each failed send is recorded and retried on the next run.
- `[email] enabled = false` turns email off completely, and then keyring is never imported or
  called.

### F2. Every pinned dependency installs on Python 3.14 for Windows from a wheel

Findings:
- Checked by doing it: `py -3.14 -m venv .venv` (Python 3.14.10), then
  `pip install --only-binary=:all: keyring pytest`. Every package came from a wheel, and every
  wheel is pure Python (`py3-none-any` / `py2.py3-none-any`), so there is no compiled code that
  would need a 3.14 build:
  keyring 25.7.0, jaraco.classes 3.4.0, jaraco.context 6.1.2, jaraco.functools 4.6.0,
  more-itertools 11.2.1, pywin32-ctypes 0.2.3 (runtime);
  pytest 9.2.0, pluggy 1.7.0, iniconfig 2.3.1, packaging 26.4, Pygments 2.21.0,
  colorama 0.4.6 (tests only).
- Web: keyring 25.7.0 ships a single `py3-none-any` wheel (piwheels mirror metadata) and is
  packaged for Python 3.14 by Arch Linux. pytest 9.1.0 (2026-06) added Python 3.15 support,
  so 3.14 was already supported.
- Build backend for the editable install: setuptools 84.2.1 (pure-Python wheel), pinned in
  `pyproject.toml`.

Verdict: true. install.ps1 still passes `--only-binary=:all:`, so if a future pin ever lacks a
wheel the install fails loudly instead of compiling.

Design changes so BackupProof still works if F2 turns out false:
- The only runtime dependency is keyring. Everything else uses the standard library:
  tomllib, sqlite3, smtplib, ssl, ctypes and msvcrt.
- keyring is imported lazily, and only when email is enabled. Without it, checks, reports and
  discover all still work.
- The app also runs as `python -m backupproof` from the repo, without the editable install.

## Build and workflow

- D1. Commits go on the existing `master` branch. The repo had no commits and you asked for
  one commit per milestone, so a feature branch off an empty history would add nothing.
  Nothing is pushed and no remote is added.
- D2. `PROMPT.md` is a personal instruction file, so it is git-ignored and not committed.
  `.claude/settings.json` is left untracked: whether it goes public is your call.
- D3. Your Claude settings deny running `powershell`, so `install.ps1`/`uninstall.ps1` were
  never run, not even to parse them. They are checked only by static pytest checks (balanced
  braces and strings, `SupportsShouldProcess`, no hardcoded profile paths). Run
  `install.ps1 -WhatIf` first; it is listed in HUMAN-STEPS.
- D4. Tests and smoke tests point `BACKUPPROOF_HOME` (the app-data override) and `TEMP`/`TMP`
  at pytest temp dirs, so they never touch the real `%LOCALAPPDATA%\BackupProof`, `%TEMP%` or
  any real drive. No test queries real volume information.
