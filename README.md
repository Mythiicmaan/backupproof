# BackupProof

**A read-only verifier that proves your external backup drive is fresh and restorable,
and emails you only when it isn't.**

| | |
|---|---|
| **What it does** | Every night it finds the backup drive by volume serial or label and works out each backup set's format (File History, Windows system image, Macrium Reflect, Veeam, plain mirror). It checks that the newest file is recent enough and that file count and size haven't dropped more than 20% since the last run. Then it reads a random sample of files in full, restores each one to `%TEMP%` and verifies it by SHA-256, and compares it with the source file when the source hasn't changed. |
| **Why** | Backups fail silently. A full drive, a disabled scheduled task or slow bit rot all look fine until the day you need a restore. BackupProof turns "I think my backups work" into a nightly, evidence-based answer. |
| **Guarantee** | It never writes to the backup drive. Drive files are only ever opened `rb`, and every write location (database, logs, lock, temp copies, generated config) is checked to be outside the drive before use. |
| **Stack** | Python 3.14, standard library only (`tomllib`, `sqlite3`, `smtplib`, `ctypes`, `msvcrt`) plus [`keyring`](#dependencies) for the SMTP password. Windows Task Scheduler for the schedule. No web server, no open ports, no admin rights at runtime. |
| **How it is tested** | 130+ pytest tests, all on **fake data** in temp folders that simulate the drive. They cover every backup format, bit rot, stale sets, file-count drops, I/O errors, an unplugged or wrong drive, the time budget, temp cleanup, alert dedupe, weekly summary timing, a fake SMTP server with a fake keyring, the lock and catch-up. Fake drive files are made read-only and snapshotted (size, mtime, SHA-256) before and after, to prove nothing on the drive changes. A smoke test runs the real CLI as a subprocess with timeouts, including the exact `pythonw` command the scheduled task uses. |

## Demo (fake data)

`.venv\Scripts\python -m scripts.demo` builds a fake drive in a temp folder, runs the CLI
against it, then deletes it. Paths below are shortened to `X:\`.

```text
> backupproof --config X:\config.toml check --no-email   (exit 0)
BackupProof check #1 at 2026-12-12 00:47: OK
Drive: X:\FakeDrive (identity not checked)

SET           STATUS  FORMAT         NEWEST  FILES  SIZE     SAMPLES
------------  ------  -------------  ------  -----  -------  --------
file-history  OK      filehistory    1.0 h   5      2.0 KB   5/5 ok
system-image  OK      windows_image  1.0 h   3      64.5 KB  3/3 ok
macrium       OK      macrium        1.0 h   1      32.0 KB  1/1 ok
veeam         OK      veeam          1.0 h   3      20.2 KB  3/3 ok
photos        OK      mirror         1.0 h   12     29.3 KB  12/12 ok

# (demo) flipped one byte in a mirrored photo; mtime unchanged

> backupproof --config X:\config.toml check --no-email --set photos   (exit 1)
BackupProof check #2 at 2026-12-12 00:47: FAIL
Drive: X:\FakeDrive (identity not checked)

SET     STATUS  FORMAT  NEWEST  FILES  SIZE     SAMPLES
------  ------  ------  ------  -----  -------  --------
photos  FAIL    mirror  1.0 h   12     29.3 KB  11/12 ok

Problems:
  [FAIL] photos: source_mismatch: 2026\album0\img000.jpg: backup differs from the unchanged source file
```

With email enabled, that FAIL would also be emailed straight away.

---

## Contents

- [What it checks](#what-it-checks)
- [Install](#install)
- [Configure](#configure)
- [Run](#run)
- [Auto-start (at logon, not before)](#auto-start-at-logon-not-before)
- [Email](#email)
- [Where things live](#where-things-live)
- [Uninstall / rollback](#uninstall--rollback)
- [Troubleshooting](#troubleshooting)
- [Dependencies](#dependencies)
- [HubWatch](#hubwatch)
- [Development](#development)
- [HUMAN-STEPS](#human-steps)

## What it checks

For each backup set in `config.toml`:

| Check | Result if it fails |
|---|---|
| Drive present, with the expected serial or label | FAIL `drive_missing` / `drive_mismatch` |
| Set folder exists, readable, not empty | FAIL `path_missing` / `access_denied` / `empty` |
| Newest file younger than `max_age_hours` | FAIL `stale` |
| File count and total size not down more than `drop_threshold_pct` (20%) since the last run | FAIL `count_drop` / `size_drop` |
| Random sample of N files (50) read in full within the budget (10 min per set) | FAIL `read_error` (I/O errors, unreadable) |
| Each sample copied to `%TEMP%`, copy re-hashed and compared, then deleted | FAIL `copy_mismatch` |
| If `source` is set and the source file is unchanged since the backup: SHA-256 source == backup | FAIL `source_mismatch` |
| Format still matches the config | WARN `format_changed` |
| Some subfolders unreadable, file vanished or changed mid-check, source folder unavailable, budget ran out before any file finished | WARN (weekly summary only) |

FAIL sends an immediate alert email. WARN shows up in `report` and the Sunday summary.

**Formats detected** (from names and extensions only; `discover` never opens files):
Windows File History (`FileHistory`, `Configuration` + `Data`, version-stamped names),
Windows system image (`WindowsImageBackup`, `Backup YYYY-MM-DD HHMMSS`, `MediaId` + `.vhdx`),
Macrium Reflect (`.mrimg .mrimgx .mrbak .mrbakx`), Veeam (`.vbk .vib .vrb .vbm`), plain mirror.

Source comparison applies to mirror and File History sets, which map files 1:1. For File
History the ` (YYYY_MM_DD HH_MM_SS UTC)` version stamp is removed to find the source file.
Point the set's `path` at the backup folder that mirrors the `source` folder.

## Install

Requirements: Windows 10/11, Python 3.14 installed for your user with the `py` launcher
(python.org installer), and about 50 MB for the venv. No admin rights needed.

In a **normal** (not elevated) PowerShell, in the repo folder (wherever you cloned it):

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -WhatIf
```

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

`-WhatIf` shows every change without making it. The installer:

1. Checks that `py -3.14` works.
2. Creates `.venv` in the repo.
3. Installs the pinned `requirements.txt` with `--only-binary=:all:` (wheels only, nothing compiled), plus BackupProof itself in editable mode, which gives `.venv\Scripts\backupproof.exe`.
4. Creates `%LOCALAPPDATA%\BackupProof`.
5. Registers the [scheduled tasks](#auto-start-at-logon-not-before).

Re-running is safe. If you move the repo folder, run `install.ps1` again so the tasks and
the editable install point to the new location.

Then follow [HUMAN-STEPS](#human-steps) to store the SMTP password and create your config.

## Configure

Create a config from what is actually on the drive. This is a read-only listing of the
top-level folders, and it prints the volume label and serial:

```powershell
.venv\Scripts\backupproof discover --output "$env:LOCALAPPDATA\BackupProof\config.toml"
```

Then edit `sender` and `recipient`, and review each set. See
[`config.example.toml`](config.example.toml) for every option with comments. Key settings:

| Setting | Default | Meaning |
|---|---|---|
| `[drive] serial` / `label` / `letter` | `letter = "H:"` | How the backup volume is found. Serial wins, then label, then letter. |
| `[check] sample_size` | 50 | Files fully verified per set per run (per-set override possible) |
| `[check] sample_budget_seconds` | 600 | Sampling time budget per set |
| `[check] drop_threshold_pct` | 20 | Max allowed drop in file count or size vs the last run (0 = off; per set) |
| `[check] copy_max_mb` | 4096 | Larger samples are read and hashed, but not copied to `%TEMP%` |
| `[check] catch_up_hours` | 20 | The logon catch-up skips if a check finished this recently |
| `[check] realert_hours` | 72 | Minimum gap between identical alert emails |
| `[check] summary_weekday` | `sunday` | Weekly summary day, or `never` |
| `[email] enabled` | `true` | When `false`, keyring is never touched and no email is sent |
| `[[sets]] path` | – | Folder relative to the drive root (`H:\` prefixes are removed) |
| `[[sets]] max_age_hours` | – | Freshness limit for the newest file |
| `[[sets]] source` | – | Optional original folder for SHA-256 comparison |

Unknown keys are rejected, so a typo can't silently turn a check off.

**One set per backup job.** `discover` lists only the drive's top-level folders. If one
folder holds several separate backups, such as `Backups\AppOne` and `Backups\AppTwo` written
by different apps, give each subfolder its own set (`path = 'Backups\AppOne'`). A single set
for the parent folder only notices when *all* of them stop, because one app still writing
keeps the "newest file" fresh. `discover` adds a reminder comment when it sees this layout.
`backupproof discover --root H:\Backups` prints the subfolders as sets.

## Run

```powershell
.venv\Scripts\backupproof check
```

```powershell
.venv\Scripts\backupproof report
```

```powershell
.venv\Scripts\backupproof discover
```

| Command | What it does |
|---|---|
| `backupproof check` | Verify all sets now, store the results, email on FAIL. Options: `--set NAME` (repeatable), `--no-email`, `--catch-up`, `--task` |
| `backupproof report` | Latest status per set, open problems, and 7 days of history (`--days N`). `--weekly` prints the summary email, `--send` emails it now, `--json` prints machine-readable JSON |
| `backupproof discover` | Read-only scan of the drive's top-level folders, printing a suggested `config.toml` (`--drive H:`, `--root DIR`, `--output FILE`) |

Global options: `--config FILE`, `-v`. `python -m backupproof ...` works the same way.

Exit codes for `check`: `0` no FAIL, `1` FAIL findings, `2` error (config, safety stop,
crash), `3` another check is running. With `--task` (scheduled tasks) findings and "already
running" return `0`, because findings arrive by email and Task Scheduler should only retry
real crashes.

## Auto-start (at logon, not before)

BackupProof is not a service and does not start at boot. `install.ps1` registers two tasks
for **your** account, which run only while you are logged on:

| Task | Trigger | Command |
|---|---|---|
| `BackupProof-Daily` | every day at 02:00 | `.venv\Scripts\pythonw.exe -m backupproof check --task` |
| `BackupProof-Logon` | at your logon (+2 min delay) | `... check --task --catch-up` (skips if a check finished in the last 20 h) |

Both use *If the task is already running: Do not start a new instance* (IgnoreNew),
*restart on failure 3 times every 1 minute*, *run as soon as possible after a missed start*,
and a 6-hour time limit. `pythonw.exe` means no console window pops up. A single-instance
lock file also stops two checks (daily, logon, manual) from overlapping.

**Pick a check time after your backup jobs.** If your backups run at night, schedule
BackupProof an hour or two after they finish, so each check sees that night's fresh backup
and never reads files that are still being written:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -DailyTime 05:00
```

Re-running the installer just updates the tasks. With a check shortly after a nightly
backup, a `max_age_hours` of about 25 flags a single missed night. 48 tolerates one missed
night and alerts on the second.

If Windows refuses the logon trigger for a non-admin account, the installer creates a
**Startup-folder shortcut** (`BackupProof catch-up.lnk`) that runs the same catch-up command
at logon.

## Email

Gmail SMTP with STARTTLS (`smtp.gmail.com:587`). Any other SMTP server works via
`smtp_host`, `smtp_port` and `security = "starttls" | "ssl"`.

- **Alerts** are sent immediately when a check finds a FAIL. The same set of problems is not
  re-sent for `realert_hours` (72 h) unless it changes or clears and comes back.
- **Weekly summary** is sent by the first run on or after Sunday (a missed Sunday is caught
  up on Monday). It holds a status per set, the week's runs, files verified, open problems,
  and any email failures.
- The password is read with `keyring.get_password("homeapps-smtp", sender)` from Windows
  Credential Manager. It is never written to config, logs or the database, and log output
  is filtered so the password can't leak. Gmail needs 2-Step Verification and an
  [app password](https://support.google.com/accounts/answer/185833).
- A failed send never stops a check. It is recorded, shown in `report`, and retried on the
  next run.
- Each email has a plain-text part and an HTML part in a fixed-width font, so the report
  tables line up in Gmail and on phones.

## Where things live

| What | Where |
|---|---|
| Config | `%LOCALAPPDATA%\BackupProof\config.toml` |
| Results database (SQLite) | `%LOCALAPPDATA%\BackupProof\backupproof.db` |
| Logs (rotating, 5 x 1 MB) | `%LOCALAPPDATA%\BackupProof\logs\backupproof.log` |
| Lock file | `%LOCALAPPDATA%\BackupProof\backupproof.lock` |
| Heartbeat for watchdogs | `%LOCALAPPDATA%\BackupProof\status.json` (state, last run, failures; rewritten after every check) |
| Temp restore copies | `%TEMP%\backupproof-*` (deleted during the run) |
| SMTP password | Windows Credential Manager, service `homeapps-smtp` (shared with other home apps) |
| Code + venv | the repo folder |

All paths are resolved at runtime. Nothing personal is stored in the repo.

## Uninstall / rollback

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -WhatIf
```

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```

This removes both scheduled tasks, startup entries (the Startup shortcut, or an HKCU `Run`
value named BackupProof), any firewall rule named `BackupProof*` (none is ever created),
and `%LOCALAPPDATA%\BackupProof`.

- `-KeepData` keeps config, database and logs.
- `-RemoveVenv` also deletes `.venv`.

The shared `homeapps-smtp` credential is kept on purpose, because other home apps use it.
Nothing on the backup drive is ever touched. To roll back to an earlier version:
`git checkout <commit>`, then re-run `install.ps1`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `drive_missing` | Drive unplugged, asleep, or the label or serial changed. Run `backupproof discover --drive H:` to see the current label and serial, and update `[drive]`. |
| `drive_mismatch` | A different disk sits at the expected letter. Check which disk is connected, or set `serial` so the right one is found under any letter. |
| `access_denied` on `WindowsImageBackup` | Windows protects that folder for Administrators only. Either give your account read access once from an elevated prompt (this changes permissions on the drive; your call), or remove the set and rely on Windows Backup's own reporting. |
| `stale` on a mirror that rarely changes | Mirrors that keep original timestamps only look as new as your newest edited file. Raise `max_age_hours`, or point the set at a folder your backup tool writes on every run. |
| `count_drop` after retention cleanup | Image tools delete old images. Set `drop_threshold_pct = 0` for image sets (discover already does). |
| `no_samples_completed` / `partial` | Sampled files are larger than the budget allows (e.g. 200 GB images). Raise `sample_budget_seconds` or lower `sample_size` for that set. |
| Email: `SMTP login rejected` | Gmail needs 2-Step Verification and an app password. Changing your Google password revokes app passwords. Re-run `keyring set` with a new one. |
| Email: `no password in Windows Credential Manager` | Run the `keyring set` command from HUMAN-STEPS for the exact `sender` address. |
| `keyring set` printed red errors such as `The term '...' is not recognized` | The clipboard held terminal text, not the app password. Many terminals copy whatever you select, which replaces the clipboard. Its first line was saved as the password and the rest ran as commands (harmlessly). Run `keyring set` again, copy the app password fresh from Google, click once in the terminal without selecting anything, then paste. Or type the 16 letters by hand. |
| `busy: another BackupProof check is running` | A scheduled check is in progress. Wait, or check Task Scheduler. |
| `safety stop` | `%LOCALAPPDATA%` or `%TEMP%` points at the backup drive. BackupProof refuses to write there. |
| Nothing happens at 02:00 | Run `Get-ScheduledTaskInfo -TaskName BackupProof-Daily`. Tasks run only while you are logged on, and the logon task catches up. Logs are in `%LOCALAPPDATA%\BackupProof\logs`. |

## Dependencies

Runtime (pinned in [`requirements.txt`](requirements.txt), installed as wheels only;
all are pure-Python and install on Python 3.14 for Windows):

| Package | Why |
|---|---|
| `keyring` 25.7.0 | Reads the SMTP password from Windows Credential Manager, so no secret lives in a file. It is imported only when email is enabled. |
| `jaraco.classes`, `jaraco.context`, `jaraco.functools`, `more-itertools` | Required by keyring (small helper libraries from the same maintainers) |
| `pywin32-ctypes` | Used by keyring's Windows backend to call the Credential Manager API through ctypes (no compiled pywin32 needed) |

Development only ([`requirements-dev.txt`](requirements-dev.txt)): `pytest` 9.2.0 (test
runner) plus its dependencies `pluggy`, `iniconfig`, `packaging`, `Pygments` and `colorama`.
Build backend for the editable install: `setuptools` 84.2.1, pinned in `pyproject.toml`.

Everything else uses the standard library: `tomllib` (config), `sqlite3` (results), `smtplib`
and `ssl` (email), `ctypes` (volume label and serial via `GetVolumeInformationW`), and `msvcrt`
(lock).

## HubWatch

HubWatch (a separate port and health watchdog) should track BackupProof as a **task-only
entry**, because BackupProof has no port or web endpoint:

- Task name: `BackupProof-Daily` (Task Scheduler root folder)
- Expected interval: 24 h. Treat it as unhealthy if the last run is older than about 26 h,
  or if `LastTaskResult` is not `0`.
- A non-zero result means BackupProof itself crashed or is misconfigured (exit `2`). Backup
  problems found by a check still return `0` and are emailed by BackupProof itself.
- Optional: also watch `BackupProof-Logon` with no interval, as information only.
- Optional, richer signal: read `%LOCALAPPDATA%\BackupProof\status.json`. `updated_at` is
  the epoch time of the last check, and `state` is `OK` / `WARN` / `FAIL` / `ERROR`. A
  skipped catch-up keeps the previous result and adds `last_skip_at`.

## Development

```bash
py -3.14 -m venv .venv
.venv/Scripts/python -m pip install --only-binary=:all: -r requirements-dev.txt
.venv/Scripts/python -m pip install --no-deps -e .
.venv/Scripts/python -m pytest
.venv/Scripts/python -m scripts.demo
```

The tests point `BACKUPPROOF_HOME`, `TEMP` and `TMP` at pytest temp folders and never touch
real drives, real app data or real credentials. See [PLAN.md](PLAN.md) for milestones and
[DECISIONS.md](DECISIONS.md) for design decisions and the preflight research.

## License

[MIT](LICENSE).

## HUMAN-STEPS

Things only you can do: they need your accounts, your drive, or your decisions. Run the
commands in a normal PowerShell in the repo folder.

- [x] **1. Review before publishing.** Commits use a GitHub noreply identity, and the repo
  is MIT-licensed under the GitHub handle (see [LICENSE](LICENSE)).
- [ ] **2. Gmail app password.** Make sure 2-Step Verification is on for the sending Google
  account, then create an app password at <https://myaccount.google.com/apppasswords>.
  App passwords are not available for Workspace accounts that block them, or with Advanced
  Protection; in that case use another SMTP provider via `smtp_host`, `smtp_port` and
  `security`.
- [ ] **3. Install.** Run `powershell -ExecutionPolicy Bypass -File .\install.ps1 -WhatIf`,
  review the output, then run it again without `-WhatIf`. If it warns that the logon task
  failed, confirm that `BackupProof catch-up.lnk` exists in `shell:startup`.
- [ ] **4. Store the SMTP password** (one-time, in Credential Manager). This entry is
  **shared by all your home apps**, so skip this step if another one already set it for the
  same sender:

  ```powershell
  .venv\Scripts\python -m keyring set homeapps-smtp <sender>
  ```

  Paste the app password when prompted. Nothing appears while you paste or type; that's
  normal. Don't select any text in the terminal before pasting, because that can replace
  the clipboard. Success is a plain prompt with no red text.
- [ ] **5. Create the config.**

  ```powershell
  .venv\Scripts\backupproof discover --output "$env:LOCALAPPDATA\BackupProof\config.toml"
  ```

  Then open that file and set `sender` and `recipient`. Check that `[drive]` shows your
  drive's label and serial. Remove sets you don't want (one-time archives make poor
  freshness checks), split folders that hold several backup jobs into one set each (see
  [Configure](#configure)), and adjust `max_age_hours` to how often each backup really
  runs. Optionally add `source = '...'` for mirror or File History sets.
- [ ] **6. First check.** Run `.venv\Scripts\backupproof check` and confirm every set is OK.
  Fix any `access_denied` or `stale` findings using [Troubleshooting](#troubleshooting).
- [ ] **7. Test email.** This verifies the flagged Gmail fact end to end.

  ```powershell
  .venv\Scripts\backupproof report --send
  ```

  Confirm the summary arrives (check spam). On failure, the message says why; see
  Troubleshooting.
- [ ] **8. Test an alert** (optional). Temporarily set one set's `max_age_hours = 0.01`, run
  `.venv\Scripts\backupproof check`, confirm the FAIL email arrives, then restore the value.
- [ ] **9. Verify the scheduled task.**

  ```powershell
  Start-ScheduledTask -TaskName BackupProof-Daily
  ```

  After it finishes, run `Get-ScheduledTaskInfo -TaskName BackupProof-Daily` (expect
  `LastTaskResult : 0`). `backupproof report` should list a run with trigger `task`.
  The next morning, check that a 02:00 run appears.
- [ ] **10. Unplugged-drive test** (optional). With the drive disconnected, run
  `.venv\Scripts\backupproof check` and expect `drive_missing` and an alert email.
- [ ] **11. HubWatch.** Once HubWatch exists, register `BackupProof-Daily` as a task-only
  entry (see [HubWatch](#hubwatch)).
