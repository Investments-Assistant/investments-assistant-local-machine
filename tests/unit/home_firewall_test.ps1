# No firewall modules, administrator rights, network adapters or configuration files needed.
$ErrorActionPreference = 'Stop'
$helper = Join-Path $PSScriptRoot '..\..\scripts\configure_windows_firewall.ps1'
$PSModuleAutoLoadingPreference = 'None'
$fixture = @{current=$null; changes=0}
$fixture.lines = @('allow 192.168.10.17/32;', 'allow 10.1.2.0/24;', 'deny all;')
function Get-Content { $fixture.lines }
function Get-NetFirewallProfile { @{Enabled='True'; DefaultInboundAction='Block'} }
function Get-NetFirewallRule { $fixture.current }
function New-NetFirewallRule {
    param($Name, $Group)
    $fixture.current = @{Name=$Name; Group=$Group}
    $fixture.changes++
}
function Remove-NetFirewallRule {
    $fixture.current = $null
    $fixture.changes++
}
function Assert-Rejected([scriptblock]$Operation) {
    try { & $Operation } catch { return }
    throw 'Expected the operation to fail closed.'
}

$params = @{LocalAddress='192.168.10.10'; AllowFile='fixture'}
$rule = & $helper @params
if ($rule.Profile -ne 'Private' -or $rule.LocalPort -ne 8443 -or
    $rule.RemoteAddress.Count -ne 2 -or $rule.LocalAddress -ne $params.LocalAddress) {
    throw 'Unexpected firewall preview.'
}
& $helper @params -Mode Apply -WhatIf
if ($fixture.changes -ne 0) { throw 'Preview or WhatIf mutated state.' }
& $helper @params -Mode Apply
if ($fixture.changes -ne 1) { throw 'The rule was not applied exactly once.' }
Assert-Rejected { & $helper @params -Mode Apply }
$fixture.current.Group = 'Unrelated'
Assert-Rejected { & $helper -Mode Rollback }
$fixture.current.Group = $rule.Group
& $helper -Mode Rollback
if ($fixture.changes -ne 2 -or $null -ne $fixture.current) { throw 'Rollback failed.' }
Assert-Rejected { & $helper -LocalAddress '0.0.0.0' -AllowFile 'fixture' }
foreach ($cidr in @('10.0.0.0/8','192.168.1.1/24','8.8.8.8/32','::1/128')) {
    $fixture.lines = @("allow $cidr;", 'deny all;')
    Assert-Rejected { & $helper @params }
}
'PASS: synthetic preview, WhatIf, apply, rollback, private clients and ownership'
