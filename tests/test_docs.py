"""README must cover the required sections and explain every pinned dependency."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
README = (REPO / "README.md").read_text(encoding="utf-8")


def test_required_sections():
    for heading in (
        "## Install",
        "## Run",
        "## Auto-start (at logon, not before)",
        "## Uninstall / rollback",
        "## Troubleshooting",
        "## Dependencies",
        "## HubWatch",
        "## HUMAN-STEPS",
        "## Demo (fake data)",
    ):
        assert heading in README, heading
    # portfolio summary comes first
    intro = README.split("## ")[0]
    for word in ("What it does", "Why", "Stack", "How it is tested"):
        assert word in intro


def test_every_pinned_dependency_is_explained():
    for req in ("requirements.txt", "requirements-dev.txt"):
        for line in (REPO / req).read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip()
            if not line or line.startswith("-r"):
                continue
            name = re.split(r"[=<>; ]", line)[0]
            assert name.lower() in README.lower(), f"{name} not explained in README"
            assert "==" in line, f"{name} is not pinned"


def test_human_steps_keyring_command_and_shared_note():
    steps = README.split("## HUMAN-STEPS", 1)[1]
    assert ".venv\\Scripts\\python -m keyring set homeapps-smtp <sender>" in steps
    assert "shared by all your home apps" in steps
    assert "install.ps1 -WhatIf" in steps
