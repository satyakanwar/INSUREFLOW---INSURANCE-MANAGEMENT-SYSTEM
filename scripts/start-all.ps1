<#
.SYNOPSIS
  Start the API Gateway and all 10 services (and optionally both portals) as separate processes.
.DESCRIPTION
  Default: background processes, logs in var\logs\<service>.log, PIDs in var\run\<service>.pid.
  -Windows opens one PowerShell window per service instead (easier to watch, noisier).
  -Only auth-service,policy-service starts a subset (the gateway is always useful to include).
  -NoReload disables uvicorn auto-reload (lower CPU on laptops).
.EXAMPLE
  .\scripts\start-all.ps1
  .\scripts\start-all.ps1 -Frontend
  .\scripts\start-all.ps1 -Only api-gateway,auth-service,product-service,quotation-service
#>
[CmdletBinding()]
param([string[]]$Only, [switch]$Windows, [switch]$Frontend, [switch]$NoReload)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\services.ps1"
Assert-Venv
$runDir = Join-Path $RepoRoot 'var\run'; $logDir = Join-Path $RepoRoot 'var\logs'
New-Item -ItemType Directory -Force -Path $runDir, $logDir | Out-Null

$selected = if ($Only) { $Services | Where-Object { $Only -contains $_.Name } } else { $Services }
foreach ($s in $selected) {
    $pidFile = Join-Path $runDir "$($s.Name).pid"
    if (Test-Path $pidFile) {
        $old = Get-Content $pidFile
        if (Get-Process -Id $old -ErrorAction SilentlyContinue) { Write-Host "skip $($s.Name): already running (pid $old)" -ForegroundColor Yellow; continue }
    }
    if (Get-NetTCPConnection -LocalPort $s.Port -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "skip $($s.Name): port $($s.Port) is in use by another process" -ForegroundColor Yellow; continue
    }
    $uvArgs = @('-m', 'uvicorn', "$($s.Package).main:create_application", '--factory', '--app-dir', "backend/$($s.Name)", '--host', '127.0.0.1', '--port', "$($s.Port)")
    if (-not $NoReload) { $uvArgs += @('--reload', '--reload-dir', "backend/$($s.Name)", '--reload-dir', 'libs/insureflow-common') }
    if ($Windows) {
        $cmd = "Set-Location '$RepoRoot'; `$host.UI.RawUI.WindowTitle='$($s.Name) :$($s.Port)'; & '$VenvPython' $($uvArgs -join ' ')"
        $p = Start-Process powershell -ArgumentList '-NoExit', '-Command', $cmd -PassThru
    } else {
        $p = Start-Process -FilePath $VenvPython -ArgumentList $uvArgs -WorkingDirectory $RepoRoot -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $logDir "$($s.Name).log") -RedirectStandardError (Join-Path $logDir "$($s.Name).err.log")
    }
    Set-Content -Path $pidFile -Value $p.Id
    Write-Host ("started {0,-22} http://localhost:{1}/docs  (pid {2})" -f $s.Name, $s.Port, $p.Id) -ForegroundColor Green
}

if ($Frontend) {
    foreach ($app in @(@{ Name = 'client-portal'; Port = 5173 }, @{ Name = 'admin-portal'; Port = 5174 })) {
        $dir = Join-Path $RepoRoot "frontend\$($app.Name)"
        $p = Start-Process powershell -ArgumentList '-NoExit', '-Command', "Set-Location '$dir'; npm run dev" -PassThru
        Set-Content -Path (Join-Path $runDir "$($app.Name).pid") -Value $p.Id
        Write-Host ("started {0,-22} http://localhost:{1}" -f $app.Name, $app.Port) -ForegroundColor Green
    }
}
Write-Host "`nWaiting for services to become healthy..."
Start-Sleep -Seconds 6
& "$PSScriptRoot\status.ps1"
Write-Host "Logs: var\logs\   Stop: .\scripts\stop-all.ps1"
