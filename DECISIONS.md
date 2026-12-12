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
- D5. No license file was added during the unattended build, because a license line needs a
  copyright holder's name. Later the owner chose MIT, with the GitHub handle as the holder
  (no real name).

## Configuration and drive detection

- D6. Set paths are stored relative to the drive root, and a leading drive letter in config
  is removed (`H:\FileHistory` becomes `FileHistory`). If Windows gives the drive another
  letter, finding it by label or serial still works.
- D7. Unknown config keys are an error, not a warning. A typo such as `max_age_hour` would
  otherwise turn a check off without anyone noticing.
- D8. The config file may be UTF-8 (with or without BOM) or UTF-16 with BOM, because
  Windows PowerShell 5.1's `>` writes UTF-16. `discover --output` always writes UTF-8.
- D9. The drive is found by serial first (strongest), then label, then letter. A volume at
  the expected letter that has the wrong label or serial is a FAIL (`drive_mismatch`) and is
  never checked. A letter-only config works, but the report marks the drive identity as
  unverified.
- D10. `[email] enabled = true` stays the default as the spec says, so a config with email
  enabled must have sender and recipient set. The example uses `example.com` placeholders.

## Verification

- D11. Each sampled file is read in a single pass: one read from the drive feeds both the
  SHA-256 and the temp copy, so drive I/O is not doubled. The temp copy is then re-hashed
  and compared, and deleted in a `finally` block.
- D12. A file bigger than `copy_max_mb` (default 4096) is read in full and hashed, but not
  copied. The same happens if copying would leave less than 512 MB free in `%TEMP%`.
  System images can be hundreds of GB and would fill the system disk. The full read still
  proves every byte is readable. This is reported as a note, not a problem.
- D13. The 10-minute budget applies to each set and covers sampling only, not the directory
  walk. When time runs out mid-file the sample is `partial`, which is not a failure; files
  not yet started are not counted.
- D14. Source comparison runs only for formats that map files 1:1 (mirror, File History). A
  source counts as unchanged if its mtime is at most backup mtime + 2 s (FAT resolution).
  This covers both copies that keep the original mtime and copies stamped at copy time. A
  newer source means the comparison is skipped (`changed`). A missing source is recorded
  but is not a problem, since deleting from the source is normal.
- D15. Severity: FAIL (alerts) covers unreadable or I/O-error files, a temp copy that differs
  from the read, and a source mismatch. WARN (summary only) covers a file that vanished or
  changed during the check, which happens when a backup tool is running.
- D17. Exit codes: 0 = no FAIL, 1 = FAIL findings, 2 = error (config, safety stop, crash),
  3 = another instance running. The scheduled tasks pass `--task`, which returns 0 whenever
  the check itself ran, even with findings or another instance running. Reasons: Task
  Scheduler's restart-on-failure would otherwise rerun a check that has already emailed
  you, and HubWatch should read the task result as "the app is healthy". Findings reach
  you by email, not through the task result.
- D18. When the drive is missing or is the wrong one, every set is stored as FAIL with that
  same problem, so `report` shows why each set wasn't checked. The alert lists the problem
  only once.
- D19. A drive found without a label or serial check is a note in the output, not a WARN.
  Otherwise every demo and test run, and every letter-only config, would show WARN forever.
- D20. Each set is isolated: an unexpected exception in one set becomes an `internal_error`
  FAIL for that set, and the other sets are still checked.
## Notifications, lock, scheduling

- D21. Alerts are deduplicated by the set of `set:code` failures. An identical alert repeats
  at most every `realert_hours` (default 72). It goes out sooner if the problems change, or
  if the previous run had no FAIL (the problem cleared and came back). This keeps the
  "email only on problems" promise without a daily email for one long-running issue. The
  Sunday summary still lists every open problem.
- D22. The weekly summary is due once per `summary_weekday` (Sunday) week. Whichever run
  first sees that no summary was sent since the most recent Sunday 00:00 sends it, so a
  missed Sunday is caught up on Monday. On a fresh install the first summary waits for a
  Sunday. A failed send does not count and is retried on the next run.
- D23. Problems clearing does not trigger an "all clear" email; that would break "email
  only on problems". The weekly summary shows that things recovered.
- D24. Outgoing mail gets a `Message-ID` on the `backupproof.invalid` domain, so the PC's
  hostname never ends up in email headers.
- D25. The single-instance lock is an msvcrt byte-range lock on
  `%LOCALAPPDATA%\BackupProof\backupproof.lock`. Windows releases it if the process dies, so
  a crash never leaves a stale lock. Task Scheduler's IgnoreNew covers one task; the lock
  covers the daily and logon tasks overlapping, and manual runs.
- D26. Catch-up: the logon task runs `check --task --catch-up`. That skips the check if one
  finished within `catch_up_hours` (default 20), so logging on at 08:00 after the 02:00 run
  does nothing. The window is 20 h, not 24 h, so a 02:00 run that finishes late still
  counts.
## Install, uninstall, docs

- D27. There are two tasks rather than one task with two triggers. The logon run needs
  `--catch-up` and the daily run must not have it. Otherwise logging on at 08:00 would
  make the next 02:00 run skip, since 18 h is under the catch-up window. HubWatch watches
  `BackupProof-Daily`.
- D28. Tasks run with LogonType Interactive (only while you are logged on) at
  RunLevel Limited. "Run whether logged on or not" would mean storing your Windows password
  or using S4U, and S4U can't reach network credentials. The always-on desktop is normally
  logged on, and the logon task plus StartWhenAvailable cover the gaps.
- D29. Non-admin accounts are sometimes refused an at-logon trigger. When that happens,
  install.ps1 falls back to a Startup-folder shortcut that runs the same catch-up command,
  and uninstall removes either one. The spec's "startup entries" (and an HKCU Run value)
  cover this case.
- D30. install.ps1 does not copy a starter config. Creating the config is listed in
  HUMAN-STEPS (`discover --output`), and `discover` refuses to overwrite an existing file.
  A copied example would collide with that and would hold placeholder sets.
- D31. uninstall.ps1 keeps `.venv` unless `-RemoveVenv` is given (it is in the repo and
  holds no data). It never removes the shared `homeapps-smtp` credential. Install creates
  no firewall rules (no server); uninstall still removes any rule named `BackupProof*` and
  explains that this may need admin.
- D32. The scheduled tasks use `pythonw.exe` so no console window appears at 02:00. The CLI
  handles `sys.stdout`/`sys.stderr` being `None`. A smoke test runs that exact
  `pythonw -m backupproof check --task` command.
- D33. Both .ps1 files are ASCII-only and use Windows PowerShell 5.1 syntax: no `??`, no
  ternary, no `&&`. PS 5.1 is what Windows 10 ships, and it reads BOM-less UTF-8 as ANSI.
- D34. A repo-hygiene test scans every file git would commit for email addresses (except
  example.com), `C:\Users\<name>` paths, tailnet hostnames, and this machine's user and
  computer name. The names are read at test time and never written down. The fake data
  uses names like `alice` and `DESKTOP-FAKE`.
## Stretch (built after all MVP tests passed)

- D35. `status.json` heartbeat in the app data folder, written atomically after every
  check. A skipped catch-up keeps the last real result and adds `last_skip_at`. A crash
  writes `state = ERROR`, but only after the write-location guard has passed. It gives
  HubWatch a richer signal than the task result, with no port.
- D36. `report --json` gives the same data as `report` in machine-readable form.
## Changes after the first real setup

- D37. Emails now have a plain-text part and an HTML part. The HTML is the same text inside
  `<pre>` in a fixed-width font, because Gmail's proportional font broke the table columns.
  It is still one body: no templates, no images, no tracking.
- D38. `discover` adds a comment when a mirror folder has 2 or more subfolders, suggesting
  one set per subfolder. The first real drive kept several apps' backups in one `Backups`
  folder, and a single set there would hide one app's backups stopping as long as another
  app kept writing. It stays a comment rather than an automatic split, since subfolders
  can also be one backup's internal structure.
- D39. `install.ps1` / `uninstall.ps1` used to say "finished" under `-WhatIf`. They now say
  the preview changed nothing.
- D40. The default daily time stays 02:00 (from the spec). The README now advises scheduling
  checks after nightly backup jobs with `install.ps1 -DailyTime`, and explains how
  `max_age_hours` (25 vs 48) decides whether one missed night or two triggers an alert.
- D16. Reading a file can update its NTFS last-access time, if the volume has access-time
  updates on. That is file-system metadata, not a write by BackupProof. Avoiding it would
  need a write-attributes handle, which would break the "read-only handles only" rule.
