# Add the user shubhakshi to the RUNNING Keycloak (realm household). household-realm.json already has her, but
# Keycloak reads that file only when the container is first created, so an existing Keycloak needs this once.
# It imports keycloak\user-shubhakshi.json (id 33333333-..., password shubhakshi-dev-pass, local dev only) with
# ifResourceExists=SKIP: re-running changes nothing. Shows the change and asks y first.
#
#   cd "D:\Gaurav Balyan\AI Agents\Streamwise\Watch Concierge"
#   .\keycloak\add-user-shubhakshi.ps1
$ErrorActionPreference = "Stop"
$kc = "/opt/keycloak/bin/kcadm.sh"
$file = Join-Path $PSScriptRoot "user-shubhakshi.json"

if (-not (docker ps --filter "name=^keycloak$" --format "{{.Names}}")) {
    Write-Host "The keycloak container is not running: run .\start-concierge.ps1 first." -ForegroundColor Red; exit 1
}
docker exec keycloak $kc config credentials --server http://localhost:8080 --realm master --user admin --password admin | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "Could not sign in to the Keycloak admin API (admin/admin)." -ForegroundColor Red; exit 1 }

$existing = docker exec keycloak $kc get users -r household -q username=shubhakshi -q exact=true --fields username
if ($existing -match "shubhakshi") { Write-Host "shubhakshi already exists in realm household: nothing to do." -ForegroundColor Green; exit 0 }

Write-Host ""
Write-Host "== Add user shubhakshi to realm household (Keycloak on this PC)" -ForegroundColor Cyan
Write-Host "   username shubhakshi, Shubhakshi Test, shubhakshi@household.test, password shubhakshi-dev-pass" -ForegroundColor DarkGray
Write-Host "   docker exec -i keycloak kcadm.sh create partialImport -r household -f - < keycloak\user-shubhakshi.json" -ForegroundColor DarkGray
if ((Read-Host "   Run this? (y/N)") -ne "y") { Write-Host "Stopped: nothing was changed." -ForegroundColor Yellow; exit 1 }

Get-Content $file -Raw | docker exec -i keycloak $kc create partialImport -r household -f -
if ($LASTEXITCODE -ne 0) { Write-Host "Import failed." -ForegroundColor Red; exit 1 }
docker exec keycloak $kc get users -r household -q username=shubhakshi -q exact=true --fields id,username,email,enabled
Write-Host "Done. Sign in as her with:  python -m common.login --logout; python -m common.login" -ForegroundColor Green
