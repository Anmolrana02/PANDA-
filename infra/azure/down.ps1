# Deletes everything the deploy made, to stop all cost (spec 07-infra E3).
$ErrorActionPreference = 'Stop'

$EnvFile = Join-Path $PSScriptRoot 'azure.env'
if (-not (Test-Path $EnvFile)) {
    [Console]::Error.WriteLine('error: no azure.env')
    exit 1
}
$line = Get-Content -Path $EnvFile -Encoding UTF8 |
    Where-Object { $_.StartsWith('AZ_RESOURCE_GROUP=') } | Select-Object -First 1
$group = if ($line) { $line.Split('=', 2)[1] } else { '' }
if (-not $group) {
    [Console]::Error.WriteLine('error: set AZ_RESOURCE_GROUP in azure.env')
    exit 1
}

Write-Host "This deletes the resource group '$group': database, files and apps."
$answer = Read-Host 'Type the resource group name to confirm'
if ($answer -cne $group) {
    Write-Host 'not the same name; nothing was deleted'
    exit 1
}
& az group delete --name $group --yes
if ($LASTEXITCODE -ne 0) {
    [Console]::Error.WriteLine('error: az group delete failed')
    exit 1
}
Write-Host "deleted $group"
exit 0
