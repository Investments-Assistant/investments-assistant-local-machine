# Preview by default. This helper never changes profile defaults, Docker rules or other services.
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet('Preview', 'Apply', 'Rollback')]
    [string]$Mode = 'Preview',
    [string]$LocalAddress,
    [string]$AllowFile = (Join-Path $PSScriptRoot '..\config\nginx\lan-allow.conf')
)

$ErrorActionPreference = 'Stop'
$name = 'InvestmentAssistant-Home-HTTPS'
$group = 'Investment Assistant Home'

function Assert-PrivateIPv4([string]$Address) {
    $ip = [System.Net.IPAddress]::Parse($Address)
    if ($ip.AddressFamily -ne 'InterNetwork' -or $ip.ToString() -ne $Address) {
        throw 'Use an explicit dotted-decimal IPv4 address.'
    }
    $bytes = $ip.GetAddressBytes()
    if ($bytes[0] -eq 10 -or
        ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31) -or
        ($bytes[0] -eq 192 -and $bytes[1] -eq 168)) { return }
    throw "Expected a private IPv4 address, received $Address."
}

if ($Mode -eq 'Rollback') {
    $rule = Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
    if (-not $rule) { return }
    if ($rule.Group -ne $group) { throw 'Refusing to remove a rule outside the helper group.' }
    if ($PSCmdlet.ShouldProcess($name, 'Remove this application HTTPS rule')) {
        $rule | Remove-NetFirewallRule
    }
    return
}

Assert-PrivateIPv4 $LocalAddress
$lines = @(Get-Content -LiteralPath $AllowFile)
if ($lines.Count -lt 2 -or $lines[-1] -ne 'deny all;') {
    throw 'Generate the restricted LAN allowlist before previewing the rule.'
}
$clients = foreach ($line in $lines[0..($lines.Count - 2)]) {
    if ($line -notmatch '^allow ([0-9.]+)/(2[4-9]|3[0-2]);$') { throw 'Unexpected allowlist entry.' }
    $address = $Matches[1]
    $prefix = [int]$Matches[2]
    Assert-PrivateIPv4 $address
    if (([System.Net.IPAddress]::Parse($address).GetAddressBytes()[3] % (1 -shl (32 - $prefix))) -ne 0) {
        throw 'Use the canonical network address for a subnet.'
    }
    "$address/$prefix"
}

$rule = @{
    Name = $name
    DisplayName = 'Investment Assistant Home HTTPS'
    Group = $group
    Direction = 'Inbound'
    Action = 'Allow'
    Protocol = 'TCP'
    Profile = 'Private'
    LocalAddress = $LocalAddress
    LocalPort = 8443
    RemoteAddress = @($clients)
    EdgeTraversalPolicy = 'Block'
}
if ($Mode -eq 'Preview') {
    [PSCustomObject]$rule
    return
}
if (Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue) {
    throw 'Existing rule preserved. Review it and use Rollback before replacing it.'
}
$profile = Get-NetFirewallProfile -PolicyStore ActiveStore -Name Private
if ($profile.Enabled -ne 'True' -or $profile.DefaultInboundAction -ne 'Block') {
    throw 'Review the effective Private profile. Enabled with default inbound Block is required.'
}
if ($PSCmdlet.ShouldProcess($name, "Allow Private inbound TCP 8443 at $LocalAddress from $($clients -join ', ')")) {
    New-NetFirewallRule @rule
}
