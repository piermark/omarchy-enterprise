# SPDX-License-Identifier: MIT
# Start on the approved Windows test client. One connection on local loopback.
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$SshTarget,
    [Parameter(Mandatory=$true)][ValidatePattern('^/tmp/oe-desktop-build\.[A-Za-z0-9]+/connect\.sh$')][string]$RemoteLauncher
)
$ErrorActionPreference = 'Stop'
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 13389)
$listener.ExclusiveAddressUse = $true
$client = $null
$ssh = $null
$started = $false
$stage = 'SSH_STARTUP'
try {
    $sshPath = (Get-Command ssh.exe -CommandType Application).Source
    $ssh = [System.Diagnostics.Process]::new()
    $ssh.StartInfo.FileName = $sshPath
    $ssh.StartInfo.Arguments = "-T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ClearAllForwardings=yes -o ForwardAgent=no -o ForwardX11=no -o ConnectTimeout=8 $SshTarget /bin/bash $RemoteLauncher"
    $ssh.StartInfo.UseShellExecute = $false
    $ssh.StartInfo.RedirectStandardInput = $true
    $ssh.StartInfo.RedirectStandardOutput = $true
    $started = $ssh.Start()
    if (-not $started) { throw 'Could not start the approved SSH connection.' }

    $stage = 'REMOTE_READINESS'
    $fromSsh = $ssh.StandardOutput.BaseStream
    $toSsh = $ssh.StandardInput.BaseStream
    $marker = [byte[]]::new(1)
    $readiness = $fromSsh.ReadAsync($marker, 0, 1)
    if (-not $readiness.Wait(60000)) { throw 'Remote readiness timed out after 60 seconds.' }
    if ($readiness.Result -ne 1 -or $marker[0] -ne 80) {
        throw 'Remote desktop did not send the expected readiness marker.'
    }
    $stage = 'WINDOWS_LOOPBACK_BIND'
    $listener.Start(1)
    $stage = 'CLIENT_ACCEPT'
    Write-Host 'Ready for one mstsc connection on 127.0.0.1:13389 (20 seconds).'
    $waiting = $listener.AcceptTcpClientAsync()
    if (-not $waiting.Wait(20000)) { throw 'No client connected.' }
    $client = $waiting.GetAwaiter().GetResult()
    $listener.Stop()
    $client.NoDelay = $true
    Write-Host 'WINDOWS_RELAY_STAGE=CLIENT_ACCEPTED'

    $stage = 'DUPLEX_TRANSFER'
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $stream = $client.GetStream()
    $toServer = $stream.CopyToAsync($toSsh)
    $toClient = $fromSsh.CopyToAsync($stream)
    $tasks = [System.Threading.Tasks.Task[]]@($toServer, $toClient)
    $first = [System.Threading.Tasks.Task]::WaitAny($tasks, 195000)
    if ($first -lt 0) { throw 'Desktop relay exceeded its deadline.' }
    $tasks[$first].GetAwaiter().GetResult()
    if ($first -eq 0) {
        $toSsh.Dispose()
        if (-not $toClient.Wait([Math]::Max(1, 195000 - [int]$clock.ElapsedMilliseconds))) {
            throw 'Desktop relay did not drain before its deadline.'
        }
    }
    # Signal EOF after the server output drains. Finally closes the other half.
    try { $client.Client.Shutdown([System.Net.Sockets.SocketShutdown]::Send) }
    catch [System.Net.Sockets.SocketException] {
        if ($_.Exception.SocketErrorCode -notin @(
            [System.Net.Sockets.SocketError]::NotConnected,
            [System.Net.Sockets.SocketError]::ConnectionReset
        )) { throw }
    }
    $stage = 'REMOTE_EXIT'
    if (-not $ssh.WaitForExit(8000)) { throw 'Remote process did not finish cleanly.' }
    if ($ssh.ExitCode -ne 0) { throw "Remote process exited with status $($ssh.ExitCode)." }
    Write-Host 'WINDOWS_RELAY_STAGE=COMPLETE'
}
catch {
    Write-Warning "WINDOWS_RELAY_FAILURE_STAGE=$stage"
    throw
}
finally {
    try {
        if ($null -ne $client) { $client.Close() }
        $listener.Stop()
    }
    finally {
        if ($null -ne $ssh) {
            try {
                if ($started -and -not $ssh.HasExited) {
                    try { $ssh.Kill() }
                    catch [System.InvalidOperationException] { if (-not $ssh.HasExited) { throw } }
                    $null = $ssh.WaitForExit(3000)
                }
            }
            finally { $ssh.Dispose() }
        }
    }
}
