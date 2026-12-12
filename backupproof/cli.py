"""Command-line interface: ``backupproof check | report | discover``."""

from __future__ import annotations

import argparse
import sys

from backupproof import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="backupproof",
        description="Read-only verifier that proves backups are fresh and restorable.",
    )
    parser.add_argument("--version", action="version", version=f"backupproof {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help(sys.stdout)
    return 0
