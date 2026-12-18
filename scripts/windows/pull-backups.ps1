# Copies new panel backups from the Ubuntu machine to this PC and checks their SHA-256.
# Keep the destination out of OneDrive: dumps hold accounting data and password hashes.
param(
    [Parameter(Mandatory = $true)][string]$SshHost,  # the panel machine's address or name
    [int]$Port = 22,
    [string]$Dest = 'C:\GPU-Backups',
    [string]$Key = "$env:USERPROFILE\.ssh\gpu_backup",
    [int]$KeepDays = 90,
    [int]$KeepAtLeast = 30
)

$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$log = Join-Path $Dest 'pull.log'

function Write-Log([string]$Message) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Message"
    Add-Content -Path $log -Value $line
    Write-Output $line
}

$knownHosts = Join-Path $Dest 'known_hosts'
$sshArgs = @('-i', "`"$Key`"", '-p', "$Port", '-o', 'BatchMode=yes', '-o', 'LogLevel=ERROR',
    '-o', 'ConnectTimeout=20', '-o', 'StrictHostKeyChecking=accept-new',
    '-o', "UserKnownHostsFile=`"$knownHosts`"", "gpubackup@$SshHost")

function Invoke-Remote([string]$Command, [string]$OutFile) {
    $errFile = "$OutFile.err"
    $p = Start-Process -FilePath 'ssh.exe' -ArgumentList ($sshArgs + $Command) -NoNewWindow -PassThru `
        -RedirectStandardOutput $OutFile -RedirectStandardError $errFile
    $null = $p.Handle  # keeps ExitCode available after the process ends
    $p.WaitForExit()
    $err = if (Test-Path $errFile) { (Get-Content -Raw $errFile) } else { '' }
    Remove-Item -Force -ErrorAction SilentlyContinue $errFile
    return @{ Code = $p.ExitCode; Error = "$err".Trim() }
}

$listFile = Join-Path $Dest '.list.tmp'
$result = Invoke-Remote 'list' $listFile
if ($result.Code -ne 0) {
    Remove-Item -Force -ErrorAction SilentlyContinue $listFile
    Write-Log "FAILED listing backups: $($result.Error)"
    exit 1
}
$entries = @(Get-Content $listFile | Where-Object { $_ })
Remove-Item -Force $listFile
if ($entries.Count -eq 0) {
    Write-Log 'FAILED: the machine reports no backups'
    exit 1
}

$new = 0
$failed = 0
foreach ($entry in $entries) {
    $name, $hash, $size = $entry -split ' '
    if ($name -notmatch '^gpu-platform-\d{8}-\d{6}\.dump$' -or $hash -notmatch '^[0-9a-f]{64}$') {
        Write-Log "FAILED: unexpected entry from the machine"
        $failed++
        continue
    }
    $target = Join-Path $Dest $name
    if (Test-Path $target) { continue }
    $part = "$target.part"
    $result = Invoke-Remote "get $name" $part
    $actual = if (Test-Path $part) { (Get-FileHash -Algorithm SHA256 $part).Hash.ToLower() } else { '' }
    if ($result.Code -eq 0 -and $actual -eq $hash) {
        Move-Item -Force $part $target
        Set-Content -Path "$target.sha256" -Value $hash -Encoding Ascii
        Write-Log "copied $name ($size bytes, checksum ok)"
        $new++
    } else {
        Remove-Item -Force -ErrorAction SilentlyContinue $part
        Write-Log "FAILED copying $name (exit $($result.Code)) $($result.Error)"
        $failed++
    }
}

$all = @(Get-ChildItem -Path $Dest -Filter 'gpu-platform-*.dump' | Sort-Object Name -Descending)
$cutoff = (Get-Date).AddDays(-$KeepDays)
$all | Select-Object -Skip $KeepAtLeast | Where-Object { $_.LastWriteTime -lt $cutoff } | ForEach-Object {
    Remove-Item -Force $_.FullName, "$($_.FullName).sha256" -ErrorAction SilentlyContinue
    Write-Log "removed old $($_.Name)"
}

Write-Log "done: $new new, $failed failed, $($all.Count) held here"
if ($failed -gt 0) { exit 1 }
