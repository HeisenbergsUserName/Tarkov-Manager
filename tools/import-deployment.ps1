#Requires -Version 7.3
# Load plain KEY=value records into this PowerShell process. Never evaluate the file.
[CmdletBinding()]
param([string] $Path = (Join-Path $PSScriptRoot '../.env.local'))
$allowed = 'PUBLIC_HOST', 'TARKOV_SSH_USER', 'TARKOV_SSH_KEY', 'TARKOV_SSH_KNOWN_HOSTS'
$values = @{}
foreach ($line in Get-Content -LiteralPath $Path -Encoding utf8 -ErrorAction Stop) {
    if ($line -match '^\s*(#|$)') { continue }
    $name, $value = $line -split '=', 2
    if ($name -cnotin $allowed -or !$value -or $values.ContainsKey($name)) {
        throw 'Expected a unique deployment variable and a non-empty value.'
    }
    $values[$name] = $value
}
foreach ($name in $values.Keys) {
    [Environment]::SetEnvironmentVariable($name, $values[$name], 'Process')
}
