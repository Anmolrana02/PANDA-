# Deploys PANDA to Azure (spec 07-infra Part E). Same steps as deploy.sh.
#   az login
#   powershell -ExecutionPolicy Bypass -File infra\azure\deploy.ps1
# Settings come from infra\azure\azure.env, read as text and never executed.
$ErrorActionPreference = 'Stop'

$Here = $PSScriptRoot
$Root = (Resolve-Path (Join-Path $Here '..\..')).Path
$EnvFile = Join-Path $Here 'azure.env'
$Image = 'ghcr.io/anmolrana02/panda-agent'
$SeedFiles = @('gold_.csv', 'caqh_.csv', 'trust.csv')
$Names = @(
    'AZ_LOCATION', 'AZ_RESOURCE_GROUP', 'AZ_PREFIX', 'AZ_BUDGET_EMAIL', 'AZ_BUDGET_AMOUNT',
    'AZ_BUDGET_START', 'AZ_AGENT_MIN_REPLICAS', 'AZ_PG_ADMIN_PASSWORD', 'CASE_OPENER_API_KEY',
    'PANDA_REPRESENTATION', 'PANDA_ENABLED_SOURCES', 'GEMINI_API_KEY', 'GEMINI_MODEL',
    'FIRECRAWL_API_KEY', 'LANGSMITH_TRACING', 'LANGSMITH_API_KEY', 'LANGSMITH_PROJECT'
)

function Stop-Deploy([string]$Message) {
    [Console]::Error.WriteLine("error: $Message")
    exit 1
}

function Get-Setting([string]$Name) {
    [Environment]::GetEnvironmentVariable($Name, 'Process')
}

function Set-Setting([string]$Name, $Value) {
    [Environment]::SetEnvironmentVariable($Name, $Value, 'Process')
}

# Runs az and stops the script if it fails.
function Invoke-Az {
    $output = & az @args
    if ($LASTEXITCODE -ne 0) { Stop-Deploy "az $($args[0]) $($args[1]) failed" }
    $output
}

function Assert-Set([string[]]$Required) {
    foreach ($name in $Required) {
        if (-not (Get-Setting $name)) { Stop-Deploy "set $name in azure.env" }
    }
}

# --- 1. settings ---

if (-not (Test-Path $EnvFile)) { Stop-Deploy 'copy azure.env.example to azure.env and fill it in' }
foreach ($name in $Names) { Set-Setting $name $null }
foreach ($line in Get-Content -Path $EnvFile -Encoding UTF8) {
    if (-not $line -or $line.StartsWith('#') -or -not $line.Contains('=')) { continue }
    $name, $value = $line.Split('=', 2)
    if ($Names -ccontains $name -and $value) { Set-Setting $name $value }
}
$Defaults = @{
    AZ_BUDGET_AMOUNT = '20'; AZ_AGENT_MIN_REPLICAS = '0'
    LANGSMITH_TRACING = 'false'; LANGSMITH_PROJECT = 'panda'
}
foreach ($name in $Defaults.Keys) {
    if (-not (Get-Setting $name)) { Set-Setting $name $Defaults[$name] }
}

Assert-Set @('AZ_LOCATION', 'AZ_RESOURCE_GROUP', 'AZ_PREFIX', 'AZ_BUDGET_EMAIL', 'AZ_BUDGET_START',
    'AZ_PG_ADMIN_PASSWORD', 'CASE_OPENER_API_KEY', 'PANDA_REPRESENTATION', 'PANDA_ENABLED_SOURCES')
if ($env:AZ_PREFIX -cnotmatch '^[a-z][a-z0-9]{2,10}$') {
    Stop-Deploy 'AZ_PREFIX: 3 to 11 lower-case letters and digits'
}
if ($env:AZ_BUDGET_START -notmatch '^[0-9]{4}-[0-9]{2}-01$') {
    Stop-Deploy 'AZ_BUDGET_START must look like 2026-12-01'
}
if ($env:AZ_PG_ADMIN_PASSWORD.Length -lt 16) {
    Stop-Deploy 'AZ_PG_ADMIN_PASSWORD needs at least 16 characters'
}
if ($env:CASE_OPENER_API_KEY.Length -lt 16) {
    Stop-Deploy 'CASE_OPENER_API_KEY needs at least 16 characters'
}
if ($env:PANDA_ENABLED_SOURCES -match 'provider_website|google_search') {
    Assert-Set @('GEMINI_API_KEY', 'GEMINI_MODEL', 'FIRECRAWL_API_KEY')
}
if ($env:LANGSMITH_TRACING -ceq 'true') { Assert-Set @('LANGSMITH_API_KEY') }
foreach ($file in $SeedFiles) {
    if (-not (Test-Path (Join-Path $Root "data_plane\seed\$file"))) {
        Stop-Deploy "data_plane\seed\$file is missing"
    }
}

# --- 2. login and image, before anything is created ---

Invoke-Az account show --output none
$commit = & git -C $Root rev-parse HEAD
if ($LASTEXITCODE -ne 0) { Stop-Deploy 'git failed' }
Set-Setting 'AZ_IMAGE_TAG' $commit.Substring(0, 7)
& docker manifest inspect "${Image}:$env:AZ_IMAGE_TAG" | Out-Null
if ($LASTEXITCODE -ne 0) {
    Stop-Deploy "${Image}:$env:AZ_IMAGE_TAG is not there: push to main, wait for the images workflow, and make the package public"
}

# --- 3. deploy ---

$group = $env:AZ_RESOURCE_GROUP
Write-Host "creating resource group $group in $env:AZ_LOCATION"
Invoke-Az group create --name $group --location $env:AZ_LOCATION --output none
Write-Host 'deploying (the database takes several minutes)'
Invoke-Az deployment group create --resource-group $group --name panda `
    --parameters (Join-Path $Here 'main.bicepparam') --output none
$storage = Invoke-Az deployment group show --resource-group $group --name panda `
    --query properties.outputs.storageAccountName.value --output tsv

# --- 4. the client CSVs (only the three the agent reads) ---

# In the environment, not on a command line.
$env:AZURE_STORAGE_KEY = Invoke-Az storage account keys list --resource-group $group `
    --account-name $storage --query '[0].value' --output tsv
try {
    foreach ($file in $SeedFiles) {
        Write-Host "uploading $file"
        Invoke-Az storage file upload --account-name $storage --share-name seed `
            --source (Join-Path $Root "data_plane\seed\$file") --path $file `
            --output none --no-progress
    }
}
finally {
    $env:AZURE_STORAGE_KEY = $null
}

# --- 5. restart, so the agent starts with the files in place ---

$revision = Invoke-Az containerapp revision list --resource-group $group --name agent `
    --query '[0].name' --output tsv
& az containerapp revision restart --resource-group $group --name agent --revision $revision --output none
if ($LASTEXITCODE -ne 0) {
    Write-Host "could not restart $revision (it may be asleep); it reads the files when it starts"
}

Write-Host 'done. The agent has no public address. Its log:'
Write-Host "  az containerapp logs show --resource-group $group --name agent --follow"
exit 0
