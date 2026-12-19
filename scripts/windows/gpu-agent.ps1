# Reads this PC's GPU sensors with nvidia-smi and posts them to the panel. It never changes fan, power or
# clock settings and never downloads a miner. Run every minute by the task install.ps1 creates (or the
# one an older setup made).
#
# Legacy miner control, kept for PCs set up with a miner; it is off unless one is given: agent.json beside the token (written by install.ps1) or
# -MinerBat. miner_kind "srbminer" is a start script (.bat or .exe) run as it is, with the miner's process
# name (miner_process) to keep exactly one copy running; "kryptex" is the Kryptex app's exe; "none" (the
# default) never stops or starts anything. The script or exe only ever comes from that file or parameter,
# never from the panel's reply.
param(
    [string]$PanelUrl = '',  # the panel's https:// address; install.ps1 always passes it
    [string]$TokenFile = (Join-Path $env:LOCALAPPDATA 'gpu-panel-agent\agent.token'),
    [string]$MinerBat = '',  # a script that starts the miner; none: no miner control
    [string]$MinerName = '',  # its process name, to keep exactly one copy running
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
if (-not $PanelUrl) { throw 'Pass -PanelUrl https://<your panel>' }
$fields = 'index,name,temperature.gpu,temperature.memory,fan.speed,utilization.gpu,power.draw,memory.used,memory.total,uuid,pci.bus_id'
$home_dir = Split-Path $TokenFile
$stopped = Join-Path $home_dir 'mining.stopped'
$restarted = Join-Path $home_dir 'miner.restarted'
$log = Join-Path $home_dir 'miner.log'
$restart_gap_minutes = 60

$MinerKind = 'none'
$KryptexExe = ''
$config_file = Join-Path $home_dir 'agent.json'
if (Test-Path $config_file) {
    $config = Get-Content -Raw $config_file | ConvertFrom-Json
    $MinerKind = [string]$config.miner_kind
    if ($MinerKind -eq 'srbminer') {
        $MinerBat = [string]$config.miner_start
        # An older install.ps1 wrote no process name: its "srbminer" was SRBMiner itself.
        $MinerName = if ($config.miner_process) { [string]$config.miner_process } else { 'SRBMiner-MULTI' }
    }
    elseif ($MinerKind -eq 'kryptex') { $KryptexExe = [string]$config.miner_start }
    else { $MinerKind = 'none' }
} elseif ($MinerBat) {
    $MinerKind = 'srbminer'
}

# What it did to the miner and when, for the next time something looks wrong. Kept short.
function Write-MinerLog([string]$text) {
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 1MB) { Move-Item -Force $log "$log.old" }
    Add-Content -Path $log -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $text" -Encoding UTF8
    $text
}
function Get-Miners {
    if (-not $MinerName) { return @() }
    @(Get-Process $MinerName -ErrorAction SilentlyContinue | Sort-Object StartTime)
}
function Start-Miner {
    if ($MinerBat -and (Test-Path $MinerBat)) {
        Start-Process -FilePath "$env:WINDIR\System32\cmd.exe" -ArgumentList '/c', "`"$MinerBat`"" -WindowStyle Minimized
    }
}
function Stop-Miners {
    if ($MinerBat) {
        Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
            Where-Object { $_.CommandLine -match [regex]::Escape((Split-Path -Leaf $MinerBat)) } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    }
    Get-Miners | Stop-Process -Force -ErrorAction SilentlyContinue
}
# The Kryptex app is closed and opened again as the panel asks; nothing else about it is touched.
function Start-Kryptex {
    if ($KryptexExe -and (Test-Path $KryptexExe)) { Start-Process -FilePath $KryptexExe }
    else { 'no Kryptex program was given at install: open Kryptex by hand' }
}
function Stop-Kryptex {
    Get-Process -Name 'Kryptex*' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# First, so that a dead card or an unreachable panel doesn't leave the miner unlooked after.
# Without a process name it can't tell whether the miner runs, so it only follows the panel's choice below.
if ($MinerKind -eq 'srbminer' -and $MinerName -and -not (Test-Path $stopped)) {
    try {
        $miners = Get-Miners
        if ($miners.Count -gt 1) {
            $miners | Select-Object -Skip 1 | Stop-Process -Force -ErrorAction SilentlyContinue
            Write-MinerLog "found $($miners.Count) copies, left the oldest"
        } elseif ($miners.Count -eq 0) {
            # A miner can't run without the card: with the card gone from Windows, a new miner would
            # be started and die again every minute.
            $nvidia = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match 'NVIDIA' })
            if ($nvidia.Count -gt 0) {
                Start-Miner
                Write-MinerLog 'no miner running, started one'
            } else {
                $note = Join-Path $home_dir 'no-card.noted'
                if (-not (Test-Path $note) -or (Get-Item $note).LastWriteTime -lt (Get-Date).AddHours(-1)) {
                    Set-Content -Path $note -Value (Get-Date -Format 's')
                    Write-MinerLog 'no NVIDIA card in Windows: miner not started'
                }
            }
        }
    } catch { "could not check the miner: $_" }
}

# nvidia-smi prints [N/A] or [Not Supported] when a card has no such sensor: that stays empty, not zero.
function Number-Or-Null([string]$text) {
    $value = 0.0
    $text = $text.Trim()
    if ([double]::TryParse($text, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$value)) { $text } else { $null }
}
function Text-Or-Null([string]$text) {
    $text = $text.Trim()
    if ($text -and -not $text.StartsWith('[')) { $text } else { $null }
}
function Whole-Or-Null([string]$text) {
    $number = Number-Or-Null $text
    if ($null -eq $number) { $null } else { [int][double]::Parse($number, [Globalization.CultureInfo]::InvariantCulture) }
}

$gpus = @(& nvidia-smi "--query-gpu=$fields" '--format=csv,noheader,nounits' | ForEach-Object {
    $c = $_ -split ','
    if ($c.Count -eq 11) {
        [ordered]@{
            index = [int]$c[0]; name = $c[1].Trim(); temp_c = Number-Or-Null $c[2]; memory_temp_c = Number-Or-Null $c[3]
            fan_percent = Number-Or-Null $c[4]; utilization_percent = Number-Or-Null $c[5]; power_w = Number-Or-Null $c[6]
            memory_used_mb = Whole-Or-Null $c[7]; memory_total_mb = Whole-Or-Null $c[8]
            # The card's own identity, so the panel knows it whichever slot it is moved to.
            uuid = Text-Or-Null $c[9]; bus_id = Text-Or-Null $c[10]
        }
    }
})
if ($LASTEXITCODE -ne 0 -or $gpus.Count -eq 0) { throw 'nvidia-smi gave no readings' }

$boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
$body = @{ gpus = $gpus; uptime_seconds = [int]((Get-Date) - $boot).TotalSeconds } | ConvertTo-Json -Depth 4
if ($DryRun) { $body; return }

$token = (Get-Content -Raw $TokenFile).Trim()
$reply = Invoke-RestMethod -Method Post -Uri "$($PanelUrl.TrimEnd('/'))/api/telemetry" -Body $body -TimeoutSec 20 `
    -ContentType 'application/json' -Headers @{ Authorization = "Bearer $token" }
"sent $($gpus.Count) readings to device: $($reply.device)"

# The owner's choice on the panel. Mining is only restarted here if the panel is what stopped it.
# Only `mining` and `restart` are used from the reply; what it says about the miner is not.
if ($MinerKind -eq 'none') {
    # No miner was chosen for this PC: nothing is ever stopped or started.
} elseif ($MinerKind -eq 'kryptex') {
    if ($reply.mining -eq $false) {
        New-Item -ItemType File -Force -Path $stopped | Out-Null
        Stop-Kryptex
        'Kryptex closed as chosen on the panel'
    } elseif ($reply.mining -eq $true -and (Test-Path $stopped)) {
        Remove-Item -Force $stopped
        Start-Kryptex
        Write-MinerLog 'Kryptex opened as chosen on the panel'
    }
} elseif ($reply.mining -eq $false) {
    New-Item -ItemType File -Force -Path $stopped | Out-Null
    Stop-Miners
    'mining stopped as chosen on the panel'
} elseif ($reply.mining -eq $true -and (Test-Path $stopped)) {
    Remove-Item -Force $stopped
    Start-Miner
    'mining resumed as chosen on the panel'
} elseif ($reply.restart -eq $true) {
    # The pool has had no shares although the miner should be working. Once an hour at most.
    $waited = (-not (Test-Path $restarted)) -or ((Get-Date) - (Get-Item $restarted).LastWriteTime).TotalMinutes -ge $restart_gap_minutes
    if ($waited) {
        New-Item -ItemType File -Force -Path $restarted | Out-Null
        Stop-Miners
        Start-Sleep -Seconds 3
        Start-Miner
        Write-MinerLog 'no shares at the pool, restarted the miner'
    }
}
