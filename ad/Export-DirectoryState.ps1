<#
  Exports Active Directory users and groups in the format staffctl reads.
  It only reads the directory; nothing is changed.

    .\Export-DirectoryState.ps1 -SearchBase 'OU=Staff,DC=example,DC=local' -Out directory.json

  Accounts with an EmployeeID are the ones staffctl manages. Accounts
  without one (admins, service accounts) are exported so their usernames
  are never reused, but staffctl leaves them alone.
#>
[CmdletBinding()]
param(
    [string]$SearchBase,
    [string]$Out = '.\directory.json'
)
$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory

$groupNames = @{}
Get-ADGroup -Filter * | ForEach-Object { $groupNames[$_.DistinguishedName] = $_.SamAccountName }

$query = @{ Filter = '*'; Properties = 'EmployeeID', 'DisplayName', 'MemberOf', 'Enabled', 'AccountExpirationDate' }
if ($SearchBase) { $query.SearchBase = $SearchBase }

$accounts = foreach ($u in Get-ADUser @query) {
    $disabledOn = $null
    if (-not $u.Enabled -and $u.AccountExpirationDate) {
        $disabledOn = $u.AccountExpirationDate.ToString('yyyy-MM-dd')
    }
    [ordered]@{
        username     = $u.SamAccountName
        employee_id  = if ($u.EmployeeID) { $u.EmployeeID } else { $null }
        display_name = if ($u.DisplayName) { $u.DisplayName } else { $u.Name }
        groups       = @($u.MemberOf | ForEach-Object { $groupNames[$_] } | Where-Object { $_ })
        enabled      = [bool]$u.Enabled
        disabled_on  = $disabledOn
    }
}

[ordered]@{
    kind     = 'ad'
    exported = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    groups   = @($groupNames.Values | Sort-Object)
    accounts = @($accounts)
} | ConvertTo-Json -Depth 4 | Set-Content -Path $Out -Encoding UTF8

Write-Host "Exported $(@($accounts).Count) accounts and $($groupNames.Count) groups to $Out"
