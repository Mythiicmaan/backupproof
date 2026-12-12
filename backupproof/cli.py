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


# ---------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help(sys.stdout)
        return EXIT_OK
    try:
        if args.command == "discover":
            return cmd_discover(args)
        parser.error(f"unknown command {args.command}")
    except ConfigError as exc:
        _err(f"config error: {exc}")
        return EXIT_ERROR
    except UnsafeWriteError as exc:
        _err(f"safety stop: {exc}")
        return EXIT_ERROR
    return EXIT_ERROR
