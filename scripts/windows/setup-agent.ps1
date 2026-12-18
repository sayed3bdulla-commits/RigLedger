# The older way to set up a PC with a token pasted by hand. The panel's add-machine command (install.ps1, with
# a code) does the same in one step and is the way to use now. Sends this PC's GPU sensors to the panel every
# minute, with no window and no administrator rights; it starts or stops no miner (see gpu-agent.ps1).
#   powershell -ExecutionPolicy Bypass -File scripts\windows\setup-agent.ps1 -PanelUrl https://<your panel>
param(
    [Parameter(Mandatory = $true)][string]$PanelUrl,
    [string]$TaskName = 'GPU Panel Sensors'
)

$ErrorActionPreference = 'Stop'
$home_dir = Join-Path $env:LOCALAPPDATA 'gpu-panel-agent'
New-Item -ItemType Directory -Force -Path $home_dir | Out-Null
$script = Join-Path $home_dir 'gpu-agent.ps1'
Copy-Item -Force (Join-Path $PSScriptRoot 'gpu-agent.ps1') $script

$secure = Read-Host -AsSecureString 'Paste the token from the Monitoring page'
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer).Trim() }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
if (-not $token) { throw 'No token was entered' }

$tokenFile = Join-Path $home_dir 'agent.token'
Set-Content -Path $tokenFile -Value $token -Encoding Ascii -NoNewline
# Only this Windows user can read it.
& icacls $tokenFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null

# Through wscript, so no console window flashes every minute.
$launcher = Join-Path $home_dir 'run-hidden.vbs'
$command = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""$script"" -PanelUrl ""$PanelUrl"""
# VBScript writes a quote inside a string as two quotes; single-quoted here so PowerShell leaves them.
Set-Content -Path $launcher -Encoding Ascii -Value ('CreateObject("WScript.Shell").Run "' + ($command -replace '"', '""') + '", 0, False')

$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "`"$launcher`""
$every = New-TimeSpan -Minutes 1
$now = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval $every
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$logon.Repetition = $now.Repetition
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
Register-ScheduledTask -Force -TaskName $TaskName -Action $action -Trigger @($now, $logon) -Settings $settings `
    -Description 'Sends GPU sensors to the panel.' | Out-Null

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script -PanelUrl $PanelUrl
"Done. Readings reach the panel every minute. To stop: Unregister-ScheduledTask -TaskName '$TaskName'"
