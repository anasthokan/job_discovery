# Fix broken PM2 job-discovery process after a failed restart, then boot new code.
# Run ON the IIS/RDP server as Administrator:
#   cd C:\Projects\Job_Discovery
#   powershell -ExecutionPolicy Bypass -File .\deploy\fix-pm2-and-restart.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

Write-Host "==> Pulling latest code..." -ForegroundColor Cyan
git pull origin remove-seed-jobs

$eco = Join-Path $root "ecosystem.config.cjs"
if (-not (Test-Path $eco)) {
  throw "Missing $eco"
}

Write-Host "==> Cleaning stale PM2 process..." -ForegroundColor Cyan
pm2 delete job-discovery 2>$null
Start-Sleep -Seconds 2

# Free port 9001 if an unmanaged uvicorn is still holding it.
$listeners = Get-NetTCPConnection -LocalPort 9001 -State Listen -ErrorAction SilentlyContinue
foreach ($row in $listeners) {
  $procId = $row.OwningProcess
  if ($procId) {
    Write-Host "Stopping PID $procId on port 9001"
    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
  }
}
Start-Sleep -Seconds 2

Write-Host "==> Starting job-discovery from ecosystem config..." -ForegroundColor Cyan
pm2 start $eco
pm2 save

Start-Sleep -Seconds 4
$health = Invoke-RestMethod -Uri "http://127.0.0.1:9001/api/health" -TimeoutSec 20
Write-Host ($health | ConvertTo-Json -Compress)

$filters = Invoke-RestMethod -Uri "http://127.0.0.1:9001/api/filters" -TimeoutSec 60
$stateCount = @($filters.states).Count
$platformCount = @($filters.platforms).Count
Write-Host "Filter states: $stateCount  platforms: $platformCount  years max: $($filters.years.max)" -ForegroundColor Green
if ($stateCount -le 1 -or $platformCount -le 1) {
  Write-Host "WARNING: saved filter options are empty. States and job boards did not load." -ForegroundColor Yellow
}
