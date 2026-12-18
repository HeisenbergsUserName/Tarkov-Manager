#Requires -Version 7.3
function Get-TarkovPublicHost {
    $address = $null
    if (![System.Net.IPAddress]::TryParse($env:PUBLIC_HOST, [ref]$address) -or
        $address.AddressFamily -ne 'InterNetwork' -or $address.ToString() -cne $env:PUBLIC_HOST) {
        throw 'Set PUBLIC_HOST to an IPv4 address.'
    }
    return $address.ToString()
}

function Invoke-TarkovRemote {
    param([Parameter(Mandatory)] [string] $RemoteCommand)
    $address = Get-TarkovPublicHost
    if ($env:TARKOV_SSH_USER -cnotmatch '^[a-zA-Z_][a-zA-Z0-9_.-]*$') {
        throw 'Set TARKOV_SSH_USER to a valid SSH user.'
    }
    foreach ($file in @($env:TARKOV_SSH_KEY, $env:TARKOV_SSH_KNOWN_HOSTS)) {
        if (!$file -or !(Test-Path -LiteralPath $file -PathType Leaf)) {
            throw 'Set TARKOV_SSH_KEY and TARKOV_SSH_KNOWN_HOSTS to existing files.'
        }
    }
    $known = (Resolve-Path -LiteralPath $env:TARKOV_SSH_KNOWN_HOSTS).Path.Replace('\','/')
    $options = @(
        '-F', 'none', '-n', '-T', '-i', $env:TARKOV_SSH_KEY,
        '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15',
        '-o', 'StrictHostKeyChecking=yes', '-o', 'GlobalKnownHostsFile=none',
        '-o', 'UpdateHostKeys=no', '-o', ('UserKnownHostsFile="' + $known + '"')
    )
    & ssh.exe @options "$env:TARKOV_SSH_USER@$address" ($RemoteCommand.Replace("`r", ''))
    if ($LASTEXITCODE -ne 0) { throw "Remote command failed ($LASTEXITCODE)" }
}
