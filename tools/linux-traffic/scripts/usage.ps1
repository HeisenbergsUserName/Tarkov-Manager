#Requires -Version 7.3
[CmdletBinding()]
param(
    [ValidateRange(1,720)] [int] $Hours = 24,
    [ValidateRange(0,10000)] [int] $Limit = 20,
    [ValidateRange(0,10000)] [int] $Recent = 0,
    [System.Net.IPAddress] $IP,
    [switch] $Json
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../../../tools/remote.ps1')
$report = 'sudo -n /usr/bin/python3 -I -B /opt/linux-traffic/live/report.py'
$report += " --hours $Hours --limit $Limit --recent $Recent"
if ($IP) {
    $address = $IP.ToString()
    if ($address -notmatch '^[0-9a-fA-F.:]+$') { throw 'Use an IP address without a zone ID.' }
    $report += " --ip $address"
}
if ($Json) { $report += ' --json' }
$previous = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    Invoke-TarkovRemote -RemoteCommand $report
    if ($LASTEXITCODE -ne 0) { throw "Usage query failed ($LASTEXITCODE)" }
} finally {
    [Console]::OutputEncoding = $previous
}
