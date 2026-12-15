# Keeps the media admin SSH tunnel open on a Windows operator workstation.
# Every media web UI binds to guest loopback, so this tunnel is the only admin path.
# Run with no switch to keep the tunnel open in this window. Use -Install to run it hidden
# at logon and re-launch it every 5 minutes if it has stopped (a mutex keeps one copy),
# -Uninstall to remove that task, and -Status to check it.
# Site values come from the ignored operator workspace: .local/media-guest-address and
# .local/media-guest-known_hosts. Nothing listens beyond workstation loopback.
param(
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$Status
)

$ErrorActionPreference = 'Stop'
$TaskName = 'homelab-media-tunnel'
$Root = Split-Path -Parent $PSScriptRoot
$Local = Join-Path $Root '.local'
$AddressFile = Join-Path $Local 'media-guest-address'
$KnownHosts = Join-Path $Local 'media-guest-known_hosts'
$LogFile = Join-Path $Local 'media-tunnel.log'
$Ports = @(5055, 7878, 8989, 9696, 8080)  # Seerr, Radarr, Sonarr, Prowlarr, qBittorrent

function Write-TunnelLog([string]$Message) {
    if ((Test-Path $LogFile) -and (Get-Item $LogFile).Length -gt 1MB) {
        Move-Item -Force $LogFile "$LogFile.old"
    }
    $line = '{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $Message
    Add-Content -LiteralPath $LogFile -Value $line -Encoding utf8
    Write-Host $line
}

function Test-LoopbackPort([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $wait = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        return ($wait.AsyncWaitHandle.WaitOne(2000) -and $client.Connected)
    } catch { return $false } finally { $client.Close() }
}

# ssh processes forwarding this tunnel's ports whose supervisor is no longer running.
function Get-OrphanTunnel {
    $supervisors = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $_.CommandLine -like '*media-tunnel.ps1*' } | ForEach-Object { $_.ProcessId })
    Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" | Where-Object {
        $_.CommandLine -like "*127.0.0.1:$($Ports[1]):127.0.0.1:$($Ports[1])*" -and
        $_.CommandLine -like '*media-guest-known_hosts*' -and
        $_.ParentProcessId -notin $supervisors
    }
}

if ($Status) {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) { "Task: $($task.State)" } else { 'Task: not installed' }
    foreach ($p in $Ports) { '127.0.0.1:{0} {1}' -f $p, $(if (Test-LoopbackPort $p) { 'open' } else { 'closed' }) }
    if (Test-Path $LogFile) { Get-Content -LiteralPath $LogFile -Tail 5 }
    exit 0
}

if ($Uninstall) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $_.CommandLine -like '*media-tunnel.ps1*' -and $_.ProcessId -ne $PID } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-OrphanTunnel | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    "Removed scheduled task $TaskName."
    exit 0
}

if ($Install) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    $logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    # Task Scheduler does not restart a task that exits, so re-launch every 5 minutes;
    # a copy that finds the supervisor already running exits at once.
    $repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5)
    $trigger = @($logon, $repeat)
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Description 'Keeps the homelab media admin SSH tunnel open' -Force | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    "Installed and started scheduled task $TaskName. Log: $LogFile"
    exit 0
}

foreach ($f in $AddressFile, $KnownHosts) {
    if (-not (Test-Path -LiteralPath $f -PathType Leaf)) { Write-Error "Missing $f"; exit 2 }
}
$address = (Get-Content -LiteralPath $AddressFile -Raw).Trim()
if ($address -notmatch '^[A-Za-z0-9.:_-]+$' -or $address.StartsWith('-')) { Write-Error 'Invalid guest address'; exit 2 }

# One copy only: a second copy would fail on the busy ports and loop.
$mutex = New-Object System.Threading.Mutex($false, "Local\$TaskName")
try { $owned = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $owned = $true }
if (-not $owned) { exit 0 }
# A console Ctrl+C or close event killed an earlier supervisor; ignore Ctrl+C here.
try { [Console]::TreatControlCAsInput = $true } catch { }

$sshArgs = @('-N', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
    '-o', "UserKnownHostsFile=$KnownHosts", '-o', 'ExitOnForwardFailure=yes',
    '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3', '-o', 'ConnectTimeout=10')
foreach ($p in $Ports) { $sshArgs += @('-L', "127.0.0.1:${p}:127.0.0.1:${p}") }
$sshArgs += "devops@$address"

$delay = 5
Write-TunnelLog "Supervisor started (pid $PID)."
while ($true) {
    $busy = $Ports | Where-Object { Test-LoopbackPort $_ }
    if ($busy) {
        # An ssh left behind by an earlier copy of this supervisor is ours to replace.
        $stale = Get-OrphanTunnel
        if ($stale) {
            $stale | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
            Write-TunnelLog "Stopped leftover tunnel ssh pid $($stale.ProcessId -join ', ')."
            Start-Sleep -Seconds 2
            continue
        }
        Write-TunnelLog "Ports already in use: $($busy -join ', '). Close the other tunnel; retrying in 30 s."
        Start-Sleep -Seconds 30
        continue
    }
    $started = Get-Date
    # Own hidden console, so console events aimed at the supervisor do not reach ssh.
    $proc = Start-Process -FilePath 'ssh.exe' -ArgumentList $sshArgs -WindowStyle Hidden -PassThru
    $null = $proc.Handle  # keep the handle so ExitCode is readable after exit
    Write-TunnelLog "Tunnel started (ssh pid $($proc.Id))."
    $misses = 0
    while (-not $proc.HasExited) {
        Start-Sleep -Seconds 20
        # Heartbeat: ssh keepalives catch a dead link; this catches a wedged forward.
        if ($proc.HasExited) { break }
        if (Test-LoopbackPort $Ports[0]) { $misses = 0 } else { $misses++ }
        if ($misses -ge 3) {
            Write-TunnelLog 'Heartbeat failed 3 times; restarting tunnel.'
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
            break
        }
    }
    $proc.WaitForExit()
    Write-TunnelLog "Tunnel exited (code $($proc.ExitCode))."
    if (((Get-Date) - $started).TotalMinutes -ge 2) { $delay = 5 } else { $delay = [Math]::Min($delay * 2, 120) }
    Write-TunnelLog "Reconnecting in $delay s."
    Start-Sleep -Seconds $delay
}
