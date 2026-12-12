"""Command-line interface: ``backupproof check | report | discover``."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from backupproof import __version__, paths
from backupproof.config import ConfigError, load_config, normalize_letter
from backupproof.safety import UnsafeWriteError, ensure_outside

log = logging.getLogger("backupproof")

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_ERROR = 2
EXIT_BUSY = 3


def _out(text: str = "") -> None:
    """Print if there is a console (pythonw has none)."""
    if sys.stdout is not None:
        try:
            print(text)
        except UnicodeEncodeError:
            print(text.encode("ascii", "replace").decode("ascii"))


def _err(text: str) -> None:
    if sys.stderr is not None:
        print(text, file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="backupproof",
        description="Read-only verifier that proves backups are fresh and restorable.",
    )
    parser.add_argument("--version", action="version", version=f"backupproof {__version__}")
    parser.add_argument("--config", type=Path, help="config file (default: %%LOCALAPPDATA%%\\BackupProof\\config.toml)")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p_check = sub.add_parser("check", help="verify all backup sets now")
    p_check.add_argument("--set", dest="sets", action="append", metavar="NAME", help="only check this set (repeatable)")
    p_check.add_argument("--catch-up", action="store_true", help="skip if a check finished within catch_up_hours")
    p_check.add_argument("--no-email", action="store_true", help="do not send any email for this run")
    p_check.add_argument(
        "--task", action="store_true", help="scheduled-task mode: quiet, exit 0 when the check itself ran"
    )

    p_report = sub.add_parser("report", help="show recent results from the database")
    p_report.add_argument("--days", type=int, default=7, help="history window in days (default 7)")
    p_report.add_argument("--weekly", action="store_true", help="print the weekly summary email text")
    p_report.add_argument("--send", action="store_true", help="email the weekly summary now (tests email setup)")
    p_report.add_argument("--json", action="store_true", help="machine-readable JSON instead of text")

    p_disc = sub.add_parser("discover", help="read-only scan of the drive's top folders; prints a suggested config")
    g = p_disc.add_mutually_exclusive_group()
    g.add_argument("--drive", help="drive letter to scan, e.g. H:")
    g.add_argument("--root", type=Path, help="folder to scan instead of a drive (e.g. a fake drive for demos)")
    p_disc.add_argument("--output", type=Path, help="write the suggested config here (UTF-8) instead of printing")
    p_disc.add_argument("--force", action="store_true", help="allow --output to overwrite an existing file")
    return parser


def _config_file(args) -> Path:
    return args.config if args.config else paths.config_path()


# ---------------------------------------------------------------------------- discover


def cmd_discover(args) -> int:
    from backupproof.discover import discover, render_config
    from backupproof.drive import get_volume_info, locate_drive

    letter = label = serial = None
    if args.root:
        root = Path(args.root)
        drive_part, tail = os.path.splitdrive(os.path.abspath(root))
        if tail in ("\\", "/") and drive_part:
            letter = drive_part.upper()
            info = get_volume_info(letter + "\\")
            if info:
                label, serial = info.label, info.serial
    elif args.drive:
        letter = normalize_letter(args.drive)
        root = Path(letter + "\\")
        info = get_volume_info(letter + "\\")
        if info:
            label, serial = info.label, info.serial
    else:
        cfg_file = _config_file(args)
        if cfg_file.is_file():
            cfg = load_config(cfg_file)
            found = locate_drive(cfg.drive)
            if not found.ok:
                _err(f"error: {found.problem.message}")
                return EXIT_ERROR
            root = found.root
            label, serial = found.label, found.serial
            letter = cfg.drive.letter if not cfg.drive.root else None
        else:
            letter = "H:"
            root = Path("H:\\")
            info = get_volume_info("H:\\")
            if info:
                label, serial = info.label, info.serial

    if not Path(root).is_dir():
        _err(f"error: {root} is not available (is the backup drive connected?)")
        return EXIT_ERROR
    result = discover(Path(root), letter=letter, label=label, serial=serial)
    text = render_config(result)
    if args.output:
        out = ensure_outside(args.output, root, "config output file")
        if out.exists() and not args.force:
            _err(f"error: {out} already exists (use --force to overwrite)")
            return EXIT_ERROR
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
        _out(f"Wrote suggested config with {len(result.sets)} set(s) to {out}")
    else:
        _out(text.rstrip("\n"))
    return EXIT_OK


# ---------------------------------------------------------------------------- check


def _log_file():
    return paths.log_dir() / "backupproof.log"


def cmd_check(args) -> int:
    from backupproof.app import guard_write_locations, perform_check
    from backupproof.drive import locate_drive
    from backupproof.lock import AlreadyRunning
    from backupproof.logsetup import setup_logging
    from backupproof.report import format_outcome, has_failures

    cfg = load_config(_config_file(args))
    if args.sets:
        known = {s.name.lower() for s in cfg.sets}
        unknown = [n for n in args.sets if n.lower() not in known]
        if unknown:
            raise ConfigError(f"unknown set name(s): {', '.join(unknown)}")
    drive = locate_drive(cfg.drive)
    guard_write_locations(drive)  # before anything is written (logs, DB, lock, temp)
    setup_logging(verbose=args.verbose, console=not args.task, log_file=_log_file())
    trigger = ("logon" if args.catch_up else "task") if args.task else "manual"
    try:
        outcome = perform_check(
            cfg,
            drive=drive,
            trigger=trigger,
            catch_up=args.catch_up,
            send_email=not args.no_email,
            only_sets=args.sets,
        )
    except AlreadyRunning as exc:
        log.warning("%s", exc)
        _err(f"busy: {exc}")
        return EXIT_OK if args.task else EXIT_BUSY
    except Exception as exc:  # write locations were verified above, so status.json is safe to write
        from backupproof.app import write_status

        try:
            write_status(error=repr(exc))
        except OSError:
            pass
        raise
    _out(format_outcome(outcome))
    if outcome.skipped:
        return EXIT_OK
    if has_failures(outcome) and not args.task:
        return EXIT_FINDINGS
    return EXIT_OK


# ---------------------------------------------------------------------------- report


def cmd_report(args) -> int:
    import time

    from backupproof import notify
    from backupproof.app import guard_write_locations
    from backupproof.config import Config
    from backupproof.db import Store
    from backupproof.drive import locate_drive
    from backupproof.logsetup import setup_logging
    from backupproof.report import format_report

    if args.days < 1:
        raise ConfigError("--days must be at least 1")
    cfg_file = _config_file(args)
    cfg = load_config(cfg_file) if (args.send or cfg_file.is_file()) else None
    if cfg is not None:
        guard_write_locations(locate_drive(cfg.drive))  # the DB/log must never be on the backup drive
    if not paths.db_path().is_file() and not args.send:
        _out("No results yet. Run `backupproof check` first.")
        return EXIT_OK
    now = time.time()
    if args.send:
        if not cfg.email.enabled:
            raise ConfigError("[email] enabled = false, so nothing can be sent")
        setup_logging(verbose=args.verbose, console=True, log_file=_log_file())
        with Store(paths.db_path()) as store:
            result = notify.send_summary_now(cfg, store, now)
        _out(result)
        return EXIT_ERROR if "FAILED" in result else EXIT_OK
    with Store(paths.db_path()) as store:
        if args.json:
            import json

            from backupproof.report import report_json

            _out(json.dumps(report_json(store, now, days=args.days), indent=2))
        elif args.weekly:
            subject, body = notify.build_summary(store, cfg or Config(), now)
            _out(f"Subject: {subject}\n\n{body}")
        else:
            _out(format_report(store, now, days=args.days))
    return EXIT_OK


def _early_file_log_allowed(args) -> bool:
    """Before the drive is known, only log to the app data folder if it can't be on the
    backup drive: it must not sit on the default backup drive letter (H:)."""
    app_drive = os.path.splitdrive(os.path.abspath(paths.app_dir()))[0].upper()
    return app_drive not in ("", "H:")


# ---------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help(sys.stdout)
        return EXIT_OK
    commands = {"check": cmd_check, "report": cmd_report, "discover": cmd_discover}
    try:
        return commands[args.command](args)
    except ConfigError as exc:
        _report_error(args, f"config error: {exc}")
        return EXIT_ERROR
    except UnsafeWriteError as exc:
        _report_error(args, f"safety stop: {exc}", allow_file=False)
        return EXIT_ERROR
    except Exception as exc:  # unexpected: log with traceback, exit 2 (task restarts up to 3x)
        _report_error(args, f"unexpected error: {exc!r}", exc_info=True)
        return EXIT_ERROR
    finally:
        from backupproof.logsetup import close_logging

        close_logging()


def _report_error(args, message: str, exc_info: bool = False, allow_file: bool = True) -> None:
    _err(message)
    logger = logging.getLogger("backupproof")
    if allow_file and not logger.handlers and getattr(args, "task", False) and _early_file_log_allowed(args):
        from backupproof.logsetup import setup_logging

        setup_logging(console=False, log_file=_log_file())
    logger.error(message, exc_info=exc_info)
