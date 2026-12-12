<#
.SYNOPSIS
    Per-user install of BackupProof. No admin rights needed.

.DESCRIPTION
    Run from the repo folder, wherever it sits, in a normal (not elevated) PowerShell:

        powershell -ExecutionPolicy Bypass -File .\install.ps1 -WhatIf    # preview only
        powershell -ExecutionPolicy Bypass -File .\install.ps1

    What it does:
      1. Checks that the py launcher can run Python 3.14.
      2. Creates .venv next to this script (py -3.14 -m venv .venv) if it is missing.
      3. Installs the pinned requirements (wheels only) and BackupProof itself (editable),
         which provides .venv\Scripts\backupproof.exe.
      4. Creates the app data folder %LOCALAPPDATA%\BackupProof (config, database, logs).
         The config itself is created by you with `backupproof discover` (see README).
      5. Registers two Task Scheduler tasks for the current user:
           BackupProof-Daily   every day at 02:00          -> backupproof check --task
           BackupProof-Logon   at logon of this user       -> backupproof check --task --catch-up
         Both tasks: run only when you are logged on, IgnoreNew (no parallel runs),
         restart on failure 3 times at 1 minute intervals, run as soon as possible after
         a missed start. If the logon task cannot be registered, a shortcut in your
         Startup folder runs the same catch-up command instead.

    Re-running is safe: existing venv, data and config are kept; tasks are updated.

.PARAMETER DailyTime
    Time of day for the daily check, HH:MM (default 02:00).

.PARAMETER SkipTasks
    Install the app but do not register scheduled tasks or startup entries.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidatePattern('^\d{1,2}:\d{2}$')]
    [string]$DailyTime = '02:00',
    [switch]$SkipTasks
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoDir     = $PSScriptRoot
$VenvDir     = Join-Path $RepoDir '.venv'
$VenvPython  = Join-Path $VenvDir 'Scripts\python.exe'
$VenvPythonW = Join-Path $VenvDir 'Scripts\pythonw.exe'
$Requirements = Join-Path $RepoDir 'requirements.txt'
$AppDir      = Join-Path $env:LOCALAPPDATA 'BackupProof'
$DailyTask   = 'BackupProof-Daily'
$LogonTask   = 'BackupProof-Logon'
$StartupLnk  = Join-Path ([Environment]::GetFolderPath('Startup')) 'BackupProof catch-up.lnk'
$CurrentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$CheckArgs   = '-m backupproof check --task'
$CatchUpArgs = '-m backupproof check --task --catch-up'

function Write-Step([string]$Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $Exe $($Arguments -join ' ')"
    }
}

function New-TaskSettings {
    New-ScheduledTaskSettingsSet `
        -MultipleInstances IgnoreNew `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit (New-TimeSpan -Hours 6) `
        -StartWhenAvailable `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries
}

function New-TaskPrincipal {
    New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Limited
}

function New-StartupShortcut {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($StartupLnk)
    $lnk.TargetPath = $VenvPythonW
    $lnk.Arguments = $CatchUpArgs
    $lnk.WorkingDirectory = $RepoDir
    $lnk.WindowStyle = 7
    $lnk.Description = 'BackupProof catch-up check at logon'
    $lnk.Save()
    Write-Host "    created startup shortcut: $StartupLnk"
}

# --- 0. Context ------------------------------------------------------------------------
$identity = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if ($identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Warning 'This installer is per-user and does not need admin rights. Prefer a normal (non-elevated) PowerShell window.'
}
Write-Host "BackupProof installer - repo: $RepoDir"

# --- 1. Python 3.14 ----------------------------------------------------------------------
Write-Step 'Checking for Python 3.14 (py launcher)'
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw 'The py launcher was not found. Install Python 3.14 from python.org (per-user) and re-run.'
}
$pyVersion = & py -3.14 -c "import sys; print(sys.version.split()[0])"
if ($LASTEXITCODE -ne 0 -or -not $pyVersion) {
    throw 'Python 3.14 is not available via "py -3.14". Install it from python.org and re-run.'
}
Write-Host "    Python $pyVersion"

# --- 2. venv -----------------------------------------------------------------------------
Write-Step 'Virtual environment'
if (Test-Path -LiteralPath $VenvPython) {
    Write-Host "    exists: $VenvDir"
}
elseif ($PSCmdlet.ShouldProcess($VenvDir, 'Create Python 3.14 virtual environment')) {
    Invoke-Checked 'py' @('-3.14', '-m', 'venv', $VenvDir)
}

# --- 3. Dependencies ---------------------------------------------------------------------
Write-Step 'Pinned dependencies (wheels only) and the backupproof command'
if ($PSCmdlet.ShouldProcess($VenvDir, 'pip install -r requirements.txt (wheels only) and pip install -e . (no deps)')) {
    Invoke-Checked $VenvPython @('-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary=:all:', '-r', $Requirements)
    Invoke-Checked $VenvPython @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-deps', '-e', $RepoDir)
}

# --- 4. App data folder ------------------------------------------------------------------
Write-Step 'App data folder'
if (Test-Path -LiteralPath $AppDir) {
    Write-Host "    exists: $AppDir"
}
elseif ($PSCmdlet.ShouldProcess($AppDir, 'Create app data folder')) {
    New-Item -ItemType Directory -Path $AppDir | Out-Null
}

# --- 5. Scheduled tasks ------------------------------------------------------------------
if ($SkipTasks) {
    Write-Step 'Skipping scheduled tasks (-SkipTasks)'
}
else {
    Write-Step 'Scheduled tasks (current user, run only when logged on)'
    if ($PSCmdlet.ShouldProcess($DailyTask, "Register scheduled task: daily at $DailyTime")) {
        $action = New-ScheduledTaskAction -Execute $VenvPythonW -Argument $CheckArgs -WorkingDirectory $RepoDir
        $trigger = New-ScheduledTaskTrigger -Daily -At $DailyTime
        Register-ScheduledTask -TaskName $DailyTask -Description 'BackupProof: daily read-only backup verification' `
            -Action $action -Trigger $trigger -Settings (New-TaskSettings) -Principal (New-TaskPrincipal) -Force | Out-Null
        Write-Host "    registered $DailyTask"
    }
    if ($PSCmdlet.ShouldProcess($LogonTask, 'Register scheduled task: at logon of the current user (catch-up)')) {
        $action = New-ScheduledTaskAction -Execute $VenvPythonW -Argument $CatchUpArgs -WorkingDirectory $RepoDir
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser
        $trigger.Delay = 'PT2M'  # give USB drives a moment to mount after logon
        try {
            Register-ScheduledTask -TaskName $LogonTask -Description 'BackupProof: catch-up check at logon if the daily run was missed' `
                -Action $action -Trigger $trigger -Settings (New-TaskSettings) -Principal (New-TaskPrincipal) -Force | Out-Null
            Write-Host "    registered $LogonTask"
            if (Test-Path -LiteralPath $StartupLnk) {
                Remove-Item -LiteralPath $StartupLnk
                Write-Host '    removed the old startup shortcut (logon task replaces it)'
            }
        }
        catch {
            Write-Warning "Could not register the at-logon task: $($_.Exception.Message)"
            Write-Warning 'Falling back to a Startup-folder shortcut that runs the same catch-up check at logon.'
            New-StartupShortcut
        }
    }
}

# --- Done --------------------------------------------------------------------------------
Write-Host ''
if ($WhatIfPreference) {
    Write-Host 'Preview finished (-WhatIf): nothing was changed. Run again without -WhatIf to install.' -ForegroundColor Yellow
    return
}
if (Test-Path -LiteralPath (Join-Path $AppDir 'config.toml')) {
    # Re-run (e.g. to change -DailyTime): setup is already done, don't repeat first-time steps.
    Write-Host "Install finished. Daily check at $DailyTime; your existing config.toml was left unchanged." -ForegroundColor Green
    return
}
Write-Host 'Install finished. Next steps (also in README -> HUMAN-STEPS):' -ForegroundColor Green
Write-Host '  1. .venv\Scripts\python -m keyring set homeapps-smtp <sender>   (skip if another home app already set it)'
Write-Host "  2. .venv\Scripts\backupproof discover --output `"$AppDir\config.toml`""
Write-Host '     then edit sender/recipient and review the sets'
Write-Host '  3. .venv\Scripts\backupproof check'
Write-Host '  4. .venv\Scripts\backupproof report --send    (test email)'
