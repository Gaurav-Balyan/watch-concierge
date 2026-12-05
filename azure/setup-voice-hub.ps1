# Phase 10: the FREE voice hub for Alexa commands (Azure Web PubSub, Free_F1: 20 connections, 20,000 messages a day,
# no charge). Agent A at home keeps one outbound WebSocket to it; the Alexa skill sends commands to it.
#
#   wps-streamwise-<subscription prefix>   Web PubSub, Free_F1, Central India, in rg-streamwise (made in Phase 8)
#
# Every change is shown first and runs only after you type y. Re-running is safe. The connection string (it holds
# the hub's ACCESS KEY) is written straight into Agent A's .env, never printed. The Alexa skill gets it later.
#
#   cd "D:\Gaurav Balyan\AI Agents\Streamwise\Watch Concierge"
#   .\azure\setup-voice-hub.ps1
$ErrorActionPreference = "Stop"
$subscription = "b2327aff-5a46-4b0c-a22f-5c36954d89eb"
$rg = "rg-streamwise"; $location = "centralindia"
$name = "wps-streamwise-" + $subscription.Substring(0, 6)       # Web PubSub names are global: make it ours
$envFile = Join-Path (Split-Path $PSScriptRoot -Parent) ".env"

function Confirm-Step($what, $commandText) {
    Write-Host ""
    Write-Host "== $what" -ForegroundColor Cyan
    Write-Host "   $commandText" -ForegroundColor DarkGray
    if ((Read-Host "   Run this? (y/N)") -ne "y") { Write-Host "Stopped: nothing more was changed." -ForegroundColor Yellow; exit 1 }
}
function Check($what) { if ($LASTEXITCODE -ne 0) { Write-Host "Failed: $what" -ForegroundColor Red; exit 1 } }

if ((az account show --query id -o tsv) -ne $subscription) {
    Confirm-Step "Switch the Azure CLI to subscription Pay-As-You-Go" "az account set --subscription $subscription"
    az account set --subscription $subscription; Check "account set"
}
if ((az provider show -n Microsoft.SignalRService --query registrationState -o tsv) -ne "Registered") {
    Confirm-Step "Enable Web PubSub in this subscription (resource provider Microsoft.SignalRService; free)" `
        "az provider register -n Microsoft.SignalRService --wait"
    az provider register -n Microsoft.SignalRService --wait; Check "provider register"
}
if (-not (az extension list --query "[?name=='webpubsub'].name" -o tsv)) {
    Confirm-Step "Install the Azure CLI extension for Web PubSub" "az extension add --name webpubsub"
    az extension add --name webpubsub --only-show-errors; Check "extension add"
}

$ErrorActionPreference = "Continue"                 # "not found" arrives on stderr: not an error here
$exists = az webpubsub show -n $name -g $rg --query name -o tsv 2>$null
$ErrorActionPreference = "Stop"
if (-not $exists) {
    Confirm-Step "Create Web PubSub $name, FREE tier (Free_F1), in $location" `
        "az webpubsub create -n $name -g $rg -l $location --sku Free_F1"
    az webpubsub create -n $name -g $rg -l $location --sku Free_F1 -o none; Check "webpubsub create"
} else {
    Write-Host "Web PubSub $name exists already."
}
$sku = az webpubsub show -n $name -g $rg --query sku.name -o tsv
if ($sku -ne "Free_F1") { Write-Host "WARNING: $name is on $sku, not Free_F1: that tier costs money." -ForegroundColor Red }

$conn = az webpubsub key show -n $name -g $rg --query primaryConnectionString -o tsv; Check "key show"
$lines = if (Test-Path $envFile) { Get-Content $envFile } else { @() }
if ($lines | Where-Object { $_ -match '^\s*VOICE_HUB_CONNECTION_STRING\s*=' }) {
    Write-Host "Agent A's .env already has VOICE_HUB_CONNECTION_STRING (left as it is)."
} else {
    Confirm-Step "Add VOICE_HUB_CONNECTION_STRING to Agent A's .env ($envFile); the value is not shown" "Add-Content .env"
    Add-Content -Path $envFile -Value "`nVOICE_HUB_CONNECTION_STRING=$conn"
}
$conn = $null
Write-Host ""
Write-Host "Done. Hub $name (Free_F1). Restart the Telegram bot: its window then says" -ForegroundColor Green
Write-Host "  [voice] listening for Alexa commands (hub 'concierge', outbound WebSocket)"
Write-Host "Test without Alexa:  python -m tools.voice_send ""play The Friend 2025"""
