"""Public-repo guard: no personal data in files that git would commit."""

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {".py", ".md", ".toml", ".txt", ".ps1", ".json", ".cfg", ".ini", ".yml", ".yaml", ""}
ALLOWED_EMAIL_DOMAINS = {"example.com", "backupproof.invalid", "anthropic.com"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
PROFILE_RE = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!you\b|<|%|\$|Public\b)([A-Za-z0-9._-]+)", re.IGNORECASE)
COMMON_WORDS = {"user", "admin", "test", "owner", "home", "pc", "desktop", "you"}


def committable_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=REPO, capture_output=True, text=True, check=True, timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git not available")
    files = [REPO / line for line in out.splitlines() if line.strip()]
    return [f for f in files if f.is_file() and f.suffix.lower() in TEXT_SUFFIXES and f.stat().st_size < 2_000_000]


def test_gitignore_covers_private_files():
    text = (REPO / ".gitignore").read_text(encoding="utf-8")
    for entry in ("data/", "logs/", "*.db", "exports/", ".env", "config.toml", ".venv/", "PROMPT.md", ".claude/settings.local.json"):
        assert entry in text, entry


def test_no_personal_data_in_committable_files():
    files = committable_files()
    assert any(f.name == "README.md" for f in files)
    names = set()
    for var in ("USERNAME", "COMPUTERNAME", "USERDOMAIN"):
        value = os.environ.get(var, "")
        if len(value) >= 3 and value.lower() not in COMMON_WORDS:
            names.add(value)
    problems = []
    for f in files:
        rel = f.relative_to(REPO)
        if rel.parts[0] == ".claude":
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        for m in EMAIL_RE.finditer(text):
            if m.group(1).lower() not in ALLOWED_EMAIL_DOMAINS:
                problems.append(f"{rel}: email address {m.group(0)}")
        for m in PROFILE_RE.finditer(text):
            problems.append(f"{rel}: profile path {m.group(0)}")
        if re.search(r"\.ts\.net\b", text, re.IGNORECASE):
            problems.append(f"{rel}: tailnet hostname")
        for name in names:
            if re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
                problems.append(f"{rel}: contains this machine's user/computer name")
    assert not problems, "\n".join(problems)


def test_private_files_not_committable():
    rels = {str(f.relative_to(REPO)).replace("\\", "/") for f in committable_files()}
    for private in ("PROMPT.md", ".claude/settings.local.json", "config.toml"):
        assert private not in rels
    assert not any(r.endswith(".db") or r.startswith(".venv/") for r in rels)
