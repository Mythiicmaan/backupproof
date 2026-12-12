"""Static checks of install.ps1 / uninstall.ps1 (they are never executed by the test suite)."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = ["install.ps1", "uninstall.ps1"]


def strip_ps(text: str) -> str:
    """Remove PowerShell comments and string contents, keep code structure."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        two = text[i : i + 2]
        if two == "<#":
            end = text.find("#>", i + 2)
            assert end != -1, "unterminated block comment"
            i = end + 2
        elif c == "#":
            end = text.find("\n", i)
            i = n if end == -1 else end
        elif two in ("@'", '@"') and text[i + 2 : i + 3] in ("\n", "\r"):
            close = "\n" + two[1] + "@"
            end = text.find(close, i + 2)
            assert end != -1, "unterminated here-string"
            i = end + len(close)
            out.append("S")
        elif c == "'":
            j = i + 1
            while True:
                j = text.find("'", j)
                assert j != -1, "unterminated single-quoted string"
                if text[j + 1 : j + 2] == "'":
                    j += 2
                    continue
                break
            i = j + 1
            out.append("S")
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "`" else 1
            assert j < n, "unterminated double-quoted string"
            i = j + 1
            out.append("S")
        elif c == "`":
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


@pytest.mark.parametrize("name", SCRIPTS)
def test_script_basics(name):
    raw = (REPO / name).read_bytes()
    raw.decode("ascii")  # ASCII only: Windows PowerShell 5.1 misreads BOM-less UTF-8
    text = raw.decode("ascii")
    assert re.search(r"\[CmdletBinding\(SupportsShouldProcess\s*=\s*\$true\)\]", text)
    assert "Set-StrictMode -Version Latest" in text
    assert "$ErrorActionPreference = 'Stop'" in text
    assert text.count("$PSCmdlet.ShouldProcess(") >= 4
    code = strip_ps(text)
    for open_, close in ("{}", "()", "[]"):
        assert code.count(open_) == code.count(close), f"unbalanced {open_}{close} in {name}"
    # never hardcode users or profile paths
    assert not re.search(r"[A-Za-z]:\\Users\\", text, re.IGNORECASE)
    assert "$env:LOCALAPPDATA" in text and "$PSScriptRoot" in text
    # never elevate or use schtasks/runas
    for banned in ("schtasks", "runas", "-Verb RunAs", "Start-Process"):
        assert banned.lower() not in text.lower()
    # a -WhatIf preview must say so instead of claiming it finished
    assert "if ($WhatIfPreference)" in text and "Preview finished (-WhatIf): nothing was changed" in text


def test_install_task_settings():
    text = (REPO / "install.ps1").read_text(encoding="ascii")
    for needle in (
        "-MultipleInstances IgnoreNew",
        "-RestartCount 3",
        "-RestartInterval (New-TimeSpan -Minutes 1)",
        "-StartWhenAvailable",
        "New-ScheduledTaskTrigger -Daily -At $DailyTime",
        "New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser",
        "-LogonType Interactive -RunLevel Limited",
        "'-m backupproof check --task'",
        "'-m backupproof check --task --catch-up'",
        "pythonw.exe",
        "'--only-binary=:all:'",
        "py -3.14",
        "[string]$DailyTime = '02:00'",
        "New-StartupShortcut",
    ):
        assert needle in text, needle
    # a re-run with an existing config must not repeat the first-time setup steps
    rerun = text.index("Join-Path $AppDir 'config.toml'")
    assert rerun < text.index("Next steps (also in README")
    assert "existing config.toml was left unchanged" in text


def test_uninstall_removes_everything():
    text = (REPO / "uninstall.ps1").read_text(encoding="ascii")
    for needle in (
        "[switch]$KeepData",
        "Unregister-ScheduledTask",
        "'BackupProof-Daily', 'BackupProof-Logon'",
        "Get-NetFirewallRule -DisplayName 'BackupProof*'",
        "Remove-NetFirewallRule",
        "CurrentVersion\\Run",
        "BackupProof catch-up.lnk",
        "Remove-Item -LiteralPath $AppDir -Recurse -Force",
    ):
        assert needle in text, needle
    assert "keyring del" in text  # explains, but does not remove, the shared credential
    assert "keyring del" not in strip_ps(text)


def test_task_names_match_between_scripts():
    install = (REPO / "install.ps1").read_text(encoding="ascii")
    uninstall = (REPO / "uninstall.ps1").read_text(encoding="ascii")
    for name in ("BackupProof-Daily", "BackupProof-Logon", "BackupProof catch-up.lnk"):
        assert name in install and name in uninstall
