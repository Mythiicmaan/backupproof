# PLAN

BackupProof is a read-only verifier for an external backup drive. It proves backups are fresh
and restorable, emails only on problems, and sends a weekly summary.

The work is built one milestone at a time. A milestone is committed only when all tests pass
(`.venv/Scripts/python -m pytest`). Judgment calls go in `DECISIONS.md`.

## M0: Preflight and scaffolding
- Preflight both flagged facts and record them in DECISIONS.md (done before this plan).
- `.gitignore`, `pyproject.toml`, pinned `requirements.txt` / `requirements-dev.txt`, package
  skeleton, `python -m backupproof --version`.

Acceptance:
- `py -3.14 -m venv .venv` and `pip install --only-binary=:all: -r requirements-dev.txt` work.
- `pytest` runs and a skeleton test passes.
- `.gitignore` covers data, logs, `*.db`, exports, `.env`, config, `.venv`, personal files and
  `.claude/settings.local.json`.

## M1: Config, paths, drive detection, write-safety guard
- `paths`: app dir = `%LOCALAPPDATA%\BackupProof` (or the `BACKUPPROOF_HOME` override), resolved
  at runtime. No hardcoded user or profile paths.
- `config`: loads `config.toml` with tomllib (UTF-8 with or without BOM). Sections `[drive]`,
  `[check]`, `[email]` and `[[sets]]`. Unknown keys and bad values raise clear errors. Set
  paths are relative to the drive root; a path that starts with a drive letter is re-based.
- `drive`: finds the backup volume by serial number or label (ctypes `GetVolumeInformationW`),
  falling back to the configured letter. An explicit `root` is allowed for demos and tests.
  The OS lookup is injectable, so tests never touch real volumes.
- `safety`: refuses any write path (DB, logs, temp copies, config output) inside the backup
  drive root.

Acceptance (pytest):
- Defaults apply, including `[email] enabled = true` and `keyring_service = "homeapps-smtp"`.
  Invalid configs give readable errors.
- Detection by serial, by label, by letter, plus missing-drive and wrong-drive cases (fake
  volume list).
- `ensure_outside` refuses paths under the drive root and allows paths elsewhere.

## M2: Scanner, format fingerprinting, `discover`
- `scan`: one read-only walk that collects file count, total bytes, newest mtime, a reservoir
  sample of N files, and unreadable directories. It skips junctions, symlinks and
  `System Volume Information` / `$RECYCLE.BIN`.
- `formats`: works only from names and extensions: File History, WindowsImageBackup, Macrium
  (`.mrimg/.mrbak/.mrimgx/.mrbakx`), Veeam (`.vbk/.vib/.vrb/.vbm`), plain mirror, empty, or
  unknown (access denied).
- `backupproof discover`: lists the drive's top-level folders (directory listings only, no file
  contents) and prints a suggested `config.toml` with the detected format per set.
  `--output` writes UTF-8 and never overwrites a file or writes onto the drive.

Acceptance (pytest):
- Each format is detected on a fake tree.
- Scan totals are exact. The sample is reproducible with a seed and roughly uniform.
- The discover output parses with tomllib, loads as a valid config, and skips system folders.

## M3: Sample verification
- For each sampled file: read it fully from the drive (`rb` only) while streaming it to a
  per-run temp dir, check the copy's SHA-256 against the read, then delete the copy.
- If a source path is configured and the source file is unchanged since the backup
  (mtime <= backup mtime + 2 s), compare SHA-256 of source and backup.
- Budget per set (default 600 s): sampling stops at the deadline. Unfinished files count as
  `partial`, not failures. A file larger than `copy_max_mb`, or one that won't fit in temp, is
  read and hashed but not copied.

Acceptance (pytest):
- A good file gives `ok`.
- A changed byte with the same mtime gives `source_mismatch` (FAIL).
- A newer source gives `changed` (skipped).
- An unreadable file gives `read_error`; a file deleted mid-check gives `vanished` (WARN).
- Budget exhaustion gives `partial`.
- No temp files are left behind, and the fake drive is byte-for-byte and mtime unchanged
  (files are made read-only during the test).

## M4: SQLite store, check orchestration, `check` and `report`
- SQLite in the app dir, with tables `runs`, `set_results`, `samples` and `notifications`.
- Per-set checks: path exists, format matches, freshness (`newest-file age <= max_age_hours`),
  set not empty, file count and size not down more than `drop_threshold_pct` (default 20 %)
  since the last run, and sample results. Status per set: OK / WARN / FAIL.
- `backupproof check` prints a table. Exit codes: 0 = no FAIL, 1 = FAIL found, 2 = error,
  3 = another instance is running. `--task` (used by scheduled tasks) returns 0 for findings
  and for "already running".
- `backupproof report`: latest status per set plus N days of history, from SQLite.

Acceptance (pytest):
- A fake drive passes.
- An old drive gives `stale`.
- Deleting more than 20 % of files between runs gives `count_drop`.
- A missing drive gives `drive_missing` for every set.
- Results persist, and the report shows them.

## M5: Notifications, lock, catch-up
- Gmail SMTP with STARTTLS (or implicit TLS). The password comes from
  `keyring.get_password(keyring_service, sender)` and is never logged.
- Alerts are sent right away when a FAIL is found. The same failure is not repeated for
  `realert_hours` (default 72) unless the set of problems changes.
- The weekly summary goes on `summary_weekday` (Sunday) or on the first run after a missed
  Sunday. A failed send is retried on the next run.
- `[email] enabled = false` means keyring is never called.
- A single-instance lock file in the app dir (msvcrt).
- `check --catch-up` skips the check if one finished within `catch_up_hours`. This is used by
  the at-logon task.

Acceptance (pytest):
- A fake SMTP server sees STARTTLS, login with the keyring password, and the right
  recipient. The password is absent from logs.
- Duplicate alerts are suppressed; a changed problem set re-alerts.
- Summary-due logic holds for Sunday, a missed Sunday and a first run.
- A disabled email never touches keyring.
- A second lock fails, and so does a catch-up run soon after another run.

## M6: CLI smoke test, install/uninstall, README
- Smoke test: runs `python -m backupproof` as a subprocess (timeout 120 s) on a fake drive:
  discover → check (OK) → corrupt one file → check (FAIL, exit 1) → `check --task` (exit 0)
  → report. No process is left running.
- `install.ps1` / `uninstall.ps1` are per-user (no admin) and support `-WhatIf`.
  - install: creates the venv, installs pinned requirements (wheels only), installs the
    package editable, and creates the app dir. The config is created with `discover`, as a
    HUMAN-STEP. It then registers two tasks:
    `BackupProof-Daily` (02:00) and `BackupProof-Logon` (catch-up). Both use IgnoreNew and
    restart on failure 3x at 1 min. If the logon trigger can't be registered, it falls back to
    a Startup-folder shortcut.
  - uninstall: removes the tasks, startup entries, any BackupProof firewall rules, and the app
    data (`-KeepData` keeps the data).
- README: portfolio summary, purpose, install, run, auto-start, uninstall/rollback,
  troubleshooting, dependencies explained, HubWatch, and HUMAN-STEPS.
- Repo hygiene test: no personal emails or profile paths in tracked text files.

Acceptance:
- All tests pass.
- Static checks on the ps1 scripts pass.
- The README has every required section.

## Stretch (only after all MVP tests pass)
- `status.json` heartbeat in the app dir, for HubWatch and other watchdogs.
- `report --json`.
