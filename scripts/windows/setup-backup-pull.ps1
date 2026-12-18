# Sets up the daily copy of panel backups to this PC: an SSH key that can only fetch backups, and a
# scheduled task for the current user. No administrator rights needed. Prints the public key.
param(
    [Parameter(Mandatory = $true)][string]$SshHost,  # the panel machine's address or name
    [int]$Port = 22,
    [string]$Dest = 'C:\GPU-Backups',
    [string]$Key = "$env:USERPROFILE\.ssh\gpu_backup",
    [string]$TaskName = 'GPU Platform Backup Pull'
)

$ErrorActionPreference = 'Stop'
$home_dir = Join-Path $env:LOCALAPPDATA 'gpu-backup'
New-Item -ItemType Directory -Force -Path $home_dir, $Dest, (Split-Path $Key) | Out-Null
$script = Join-Path $home_dir 'pull-backups.ps1'
Copy-Item -Force (Join-Path $PSScriptRoot 'pull-backups.ps1') $script

if (-not (Test-Path $Key)) {
    # No passphrase: the task runs unattended. On the server this key can only fetch backups.
    $p = Start-Process -FilePath 'ssh-keygen.exe' -NoNewWindow -Wait -PassThru `
        -ArgumentList @('-q', '-t', 'ed25519', '-C', 'gpu-backup', '-N', '""', '-f', "`"$Key`"")
    if ($p.ExitCode -ne 0) { throw 'ssh-keygen failed' }
}

$arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`" " +
    "-SshHost $SshHost -Port $Port -Dest `"$Dest`" -Key `"$Key`""
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
# 04:30 is after the 03:30 backup; StartWhenAvailable catches up if this PC was off.
$triggers = @((New-ScheduledTaskTrigger -Daily -At '04:30'), (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings -Force | Out-Null

Write-Output "Scheduled task: $TaskName"
Write-Output "Backups folder: $Dest"
Write-Output 'Public key (safe to share; add it on the Ubuntu machine):'
Get-Content "$Key.pub"
