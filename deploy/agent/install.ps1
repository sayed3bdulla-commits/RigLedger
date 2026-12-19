# Adds this Windows PC to the GPU panel, with no administrator rights. Run the command the panel shows:
#   powershell -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create((irm https://<panel>/agent/install.ps1))) -Code <code>"
#
# It swaps the code for this PC's own token (kept in a file only this Windows user can read) and installs the
# agent, which finds the cards (nvidia-smi) and sends their readings every minute from a hidden scheduled task.
# It never changes fan, power or clock settings and never downloads or starts a miner unless told to (legacy,
# for PCs that mine when not rented):
#   -MinerStart <path>    optional: a .bat or .exe that starts your miner, run as it is (no arguments). The agent
#                         then keeps it running.
#   -MinerProcess <name>  optional, with -MinerStart: the miner's process name, so exactly one copy is kept running.
# Run again with a new code from the panel to replace this PC's token (the old one stops working); miner settings
# from an earlier install are kept unless new ones are given. Prints nothing secret.
param(
    [Parameter(Mandatory = $true)][string]$Code,
    [string]$MinerStart = '',
    [string]$MinerProcess = '',
    [string]$TaskName = 'GPU Panel Sensors'
)

$ErrorActionPreference = 'Stop'
$PanelUrl = '__PANEL_URL__'
if (-not $PanelUrl.StartsWith('https://')) {
    throw ('This copy of install.ps1 has no panel address, because the panel has no public host name set ' +
        '(ALLOWED_HOSTS). Set it, then use the install command the panel shows.')
}
if ($Code -notmatch '^[A-Za-z0-9_-]{16,200}$') { throw 'Give the code from the panel: ... install.ps1))) -Code <code>' }
if ($MinerProcess -and $MinerProcess -notmatch '^[A-Za-z0-9._+-]{1,64}$') { throw "'$MinerProcess' is not a process name. The code was not used." }
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$home_dir = Join-Path $env:LOCALAPPDATA 'gpu-panel-agent'
$tokenFile = Join-Path $home_dir 'agent.token'
$configFile = Join-Path $home_dir 'agent.json'
$script = Join-Path $home_dir 'gpu-agent.ps1'
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    throw 'nvidia-smi was not found. Install the NVIDIA driver, then run the command again. The code was not used.'
}

# Which miner the agent may stop and start: the one given now, else what an earlier install of this PC had.
$kind = 'none'; $start = ''; $process = ''
if ($MinerStart) {
    $kind = 'srbminer'; $start = $MinerStart.Trim().Trim('"'); $process = $MinerProcess
} elseif (Test-Path $configFile) {
    $old = Get-Content -Raw $configFile | ConvertFrom-Json
    if (@('srbminer', 'kryptex') -contains [string]$old.miner_kind) {
        $kind = [string]$old.miner_kind; $start = [string]$old.miner_start; $process = [string]$old.miner_process
        if ($kind -eq 'srbminer' -and -not $process) { $process = 'SRBMiner-MULTI' }  # what that install meant
    }
} elseif ((Test-Path $tokenFile) -and (Test-Path $script)) {
    # Set up with the older setup-agent.ps1: its agent kept the miner script named in its own copy running.
    $oldAgent = Get-Content -Raw $script
    $bat = [regex]::Match($oldAgent, "\[string\]\`$MinerBat\s*=\s*'([^']+)'").Groups[1].Value
    $name = [regex]::Match($oldAgent, "\[string\]\`$MinerName\s*=\s*'([^']+)'").Groups[1].Value
    if ($bat -and (Test-Path -LiteralPath $bat -PathType Leaf)) { $kind = 'srbminer'; $start = $bat; $process = $name }
}

'==> downloading the agent'
try { $agent = Invoke-RestMethod -Uri "$PanelUrl/agent/gpu-agent.ps1" -TimeoutSec 60 }
catch { throw "Could not download the agent from $PanelUrl. Check this PC's internet connection. The code was not used." }
$parseErrors = $null
if ($agent -is [string]) {
    [void][System.Management.Automation.Language.Parser]::ParseInput($agent, [ref]$null, [ref]$parseErrors)
}
if ($agent -isnot [string] -or $parseErrors -or $agent -notmatch 'nvidia-smi') {
    throw "What came back from $PanelUrl is not the agent. The code was not used."
}

'==> exchanging the code for this PC''s token'
$body = @{ code = $Code; hostname = $env:COMPUTERNAME } | ConvertTo-Json
try {
    $reply = Invoke-RestMethod -Method Post -Uri "$PanelUrl/api/agent/enroll" -Body $body `
        -ContentType 'application/json' -TimeoutSec 60
} catch {
    $status = 0
    if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
    if ($status -eq 400) {
        throw 'The panel did not accept the code: it is wrong, already used or replaced by a newer one. Make a new one on the panel.'
    }
    if ($status -eq 429) { throw 'Too many wrong codes were tried from this address. Wait 15 minutes, then try again.' }
    if ($status -ne 0) { throw "The panel answered HTTP $status. Nothing was installed." }
    throw "Could not reach the panel at $PanelUrl. Nothing was installed; the code still works, so run the command again."
}
$Code = $null
$body = $null
$token = [string]$reply.token
if ($token -notmatch '^[A-Za-z0-9_-]{20,256}$') { throw "The panel's answer has no usable token. Make a new code." }
# The agent runs this file as it is, so it must exist here. The code is used by now, so a wrong path doesn't stop
# the install: it is kept, and the agent starts the miner once the file is there.
if ($start -and -not (Test-Path -LiteralPath $start -PathType Leaf)) {
    "warning: the miner start path was not found on this PC: $start"
    '         Only a path is accepted, with no arguments (for example C:\miners\start.bat): put the arguments in the .bat.'
}

'==> installing the agent'
New-Item -ItemType Directory -Force -Path $home_dir | Out-Null
# Made empty and locked to this Windows user first, then filled: the token is never readable by others.
New-Item -ItemType File -Force -Path $tokenFile | Out-Null
& icacls $tokenFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not limit $tokenFile to this Windows user." }
Set-Content -Path $tokenFile -Value $token -Encoding Ascii -NoNewline
$token = $null
# Fixed here at install. The agent never takes a miner from a reply.
@{ panel_url = $PanelUrl; miner_kind = $kind; miner_start = $start; miner_process = $process } | ConvertTo-Json |
    Set-Content -Path $configFile -Encoding UTF8
Set-Content -Path $script -Value $agent -Encoding UTF8
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $home_dir 'mining.stopped')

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

'==> first reading'
& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $script -PanelUrl $PanelUrl 2>&1 |
    ForEach-Object { "    $_" }
if ($LASTEXITCODE -ne 0) { '    the first reading failed; the agent tries again every minute.' }

if ($kind -eq 'none') { 'miner control: none; nothing is stopped or started.' }
else { "miner control: the panel can stop and start $start" }
"To stop sending readings: Unregister-ScheduledTask -TaskName '$TaskName'"
"ready: $($reply.device)"
