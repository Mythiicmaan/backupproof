<#
.SYNOPSIS
    Remove BackupProof for the current user (rollback of install.ps1). No admin rights needed.

.DESCRIPTION
    Run from the repo folder in a normal PowerShell:

        powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -WhatIf      # preview only
        powershell -ExecutionPolicy Bypass -File .\uninstall.ps1              # remove everything
        powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -KeepData    # keep config, DB, logs

    Removes:
      - Task Scheduler tasks BackupProof-Daily and BackupProof-Logon
      - startup entries: the Startup-folder shortcut and an HKCU Run value named BackupProof
      - firewall rules whose display name starts with BackupProof (install creates none,
        because BackupProof has no web server; removing an existing rule may need admin)
      - the app data folder %LOCALAPPDATA%\BackupProof (config, database, logs) unless -KeepData
      - the .venv folder only with -RemoveVenv

    It never removes the shared SMTP password (keyring service "homeapps-smtp"): other home
    apps use it too. It never touches the backup drive.

.PARAMETER KeepData
    Keep %LOCALAPPDATA%\BackupProof (config.toml, backupproof.db, logs).

.PARAMETER RemoveVenv
    Also delete the .venv folder in the repo.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$KeepData,
    [switch]$RemoveVenv
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoDir    = $PSScriptRoot
$VenvDir    = Join-Path $RepoDir '.venv'
$AppDir     = Join-Path $env:LOCALAPPDATA 'BackupProof'
$TaskNames  = @('BackupProof-Daily', 'BackupProof-Logon')
$StartupLnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'BackupProof catch-up.lnk'
$RunKey     = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'

function Write-Step([string]$Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

# --- 1. Scheduled tasks ------------------------------------------------------------------
Write-Step 'Scheduled tasks'
foreach ($name in $TaskNames) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($null -eq $task) {
        Write-Host "    not found: $name"
        continue
    }
    if ($PSCmdlet.ShouldProcess($name, 'Stop and unregister scheduled task')) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "    removed: $name"
    }
}

# --- 2. Startup entries ------------------------------------------------------------------
Write-Step 'Startup entries'
if (Test-Path -LiteralPath $StartupLnk) {
    if ($PSCmdlet.ShouldProcess($StartupLnk, 'Delete startup shortcut')) {
        Remove-Item -LiteralPath $StartupLnk
        Write-Host "    removed: $StartupLnk"
    }
}
else {
    Write-Host '    no startup shortcut'
}
$runValue = Get-ItemProperty -Path $RunKey -Name 'BackupProof' -ErrorAction SilentlyContinue
if ($null -ne $runValue) {
    if ($PSCmdlet.ShouldProcess("$RunKey\BackupProof", 'Delete Run registry value')) {
        Remove-ItemProperty -Path $RunKey -Name 'BackupProof'
        Write-Host '    removed HKCU Run value BackupProof'
    }
}
else {
    Write-Host '    no HKCU Run value'
}

# --- 3. Firewall rules -------------------------------------------------------------------
Write-Step 'Firewall rules'
$rules = @(Get-NetFirewallRule -DisplayName 'BackupProof*' -ErrorAction SilentlyContinue)
if ($rules.Count -eq 0) {
    Write-Host '    none (BackupProof never opens ports)'
}
foreach ($rule in $rules) {
    if ($PSCmdlet.ShouldProcess($rule.DisplayName, 'Remove firewall rule')) {
        try {
            Remove-NetFirewallRule -Name $rule.Name
            Write-Host "    removed: $($rule.DisplayName)"
        }
        catch {
            Write-Warning "Could not remove firewall rule '$($rule.DisplayName)' (needs an elevated PowerShell): $($_.Exception.Message)"
        }
    }
}

# --- 4. App data -------------------------------------------------------------------------
Write-Step 'App data'
if ($KeepData) {
    Write-Host "    kept (-KeepData): $AppDir"
}
elseif (Test-Path -LiteralPath $AppDir) {
    if ($PSCmdlet.ShouldProcess($AppDir, 'Delete app data folder (config, database, logs)')) {
        try {
            Remove-Item -LiteralPath $AppDir -Recurse -Force
            Write-Host "    removed: $AppDir"
        }
        catch {
            Write-Warning "Could not delete $AppDir (is a check still running?): $($_.Exception.Message)"
        }
    }
}
else {
    Write-Host '    no app data folder'
}

# --- 5. venv -----------------------------------------------------------------------------
if ($RemoveVenv -and (Test-Path -LiteralPath $VenvDir)) {
    Write-Step 'Virtual environment'
    if ($PSCmdlet.ShouldProcess($VenvDir, 'Delete virtual environment')) {
        Remove-Item -LiteralPath $VenvDir -Recurse -Force
        Write-Host "    removed: $VenvDir"
    }
}

Write-Host ''
if ($WhatIfPreference) {
    Write-Host 'Preview finished (-WhatIf): nothing was changed. Run again without -WhatIf to uninstall.' -ForegroundColor Yellow
    return
}
Write-Host 'Uninstall finished.' -ForegroundColor Green
Write-Host 'Kept on purpose: the shared SMTP password (keyring service homeapps-smtp, used by other home apps).'
Write-Host 'To remove it anyway: .venv\Scripts\python -m keyring del homeapps-smtp <sender>'
