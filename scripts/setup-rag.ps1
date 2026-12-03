<#
.SYNOPSIS
  One-click setup for the Microsoft Foundry + Azure Blob changes (ADR-018). Safe to re-run.
.DESCRIPTION
  1. Stops running services
  2. Installs the shared library and the assistant/document service dependencies (from each service folder)
  3. Checks the new packages import
  4. Runs the database migrations (all services; adds the new columns)
  5. Runs the assistant, document and shared-library tests (offline, mocked Azure)
  6. If FOUNDRY_ENDPOINT is set in backend\assistant-service\.env, checks the model connection (probe)
  7. Starts all services and both portals
  Everything is also written to var\logs\setup-rag.log.
.EXAMPLE
  .\setup-rag.cmd                       (double-click it, or run it in the terminal)
  .\scripts\setup-rag.ps1 -SkipTests -NoStart
#>
[CmdletBinding()]
param([switch]$SkipTests, [switch]$NoStart)
$ErrorActionPreference = 'Continue'
. "$PSScriptRoot\services.ps1"
Set-Location $RepoRoot
$logDir = Join-Path $RepoRoot 'var\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir 'setup-rag.log'
try { Start-Transcript -Path $log -Force | Out-Null } catch { }

# Run a native command so its output also lands in the log (PowerShell 5.1 transcripts miss direct console output).
function Run([scriptblock]$block) { & $block 2>&1 | ForEach-Object { "$_" } }
function Step($n, $text) { Write-Host "`n==> [$n/7] $text" -ForegroundColor Cyan }
function Fail($text) {
    Write-Host "`nSETUP STOPPED: $text" -ForegroundColor Red
    Write-Host "Send the file $log (or the red text above) to Claude." -ForegroundColor Yellow
    try { Stop-Transcript | Out-Null } catch { }
    exit 1
}

if (-not (Test-Path $VenvPython)) {
    Fail "Python virtual environment not found at $VenvPython. Run .\scripts\setup.ps1 once first."
}

Step 1 'Stopping running services'
& "$PSScriptRoot\stop-all.ps1" 2>$null | Out-Null
Write-Host '  done'

Step 2 'Installing Python packages'
Run { & $VenvPython -m pip install --quiet --disable-pip-version-check -e (Join-Path $RepoRoot 'libs\insureflow-common') }
if ($LASTEXITCODE -ne 0) { Fail 'Installing libs\insureflow-common failed (see the pip error above).' }
foreach ($svc in 'assistant-service', 'document-service') {
    Write-Host "  $svc"
    Push-Location (Join-Path $RepoRoot "backend\$svc")   # requirements use paths relative to the service folder
    Run { & $VenvPython -m pip install --quiet --disable-pip-version-check -r requirements.txt }
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { Fail "Installing requirements for $svc failed (see the pip error above)." }
}

Step 3 'Checking the new packages'
Run { & $VenvPython -c "import defusedxml, httpx, azure.storage.blob, azure.identity, insureflow_common.storage, insureflow_common.retry; print('  packages OK')" }
if ($LASTEXITCODE -ne 0) { Fail 'A required package is missing (see the error above).' }

Step 4 'Database migrations (PostgreSQL must be running)'
Run { & $VenvPython scripts\devtool.py migrate }
if ($LASTEXITCODE -ne 0) { Fail 'Migrations failed. Is PostgreSQL running? (Services app: postgresql-x64-16)' }

if (-not $SkipTests) {
    Step 5 'Tests: shared library, document-service, assistant-service'
    $suites = @(
        @{ Name = 'insureflow-common'; Dir = 'libs\insureflow-common' },
        @{ Name = 'document-service';  Dir = 'backend\document-service' },
        @{ Name = 'assistant-service'; Dir = 'backend\assistant-service' }
    )
    $failed = @()
    foreach ($t in $suites) {
        Write-Host "  pytest $($t.Name)" -ForegroundColor Gray
        Push-Location (Join-Path $RepoRoot $t.Dir)
        Run { & $VenvPython -m pytest -q -p no:cacheprovider }
        if ($LASTEXITCODE -ne 0) { $failed += $t.Name }
        Pop-Location
    }
    if ($failed.Count) { Fail "Tests failed in: $($failed -join ', ')" }
} else { Step 5 'Tests skipped (-SkipTests)' }

Step 6 'Microsoft Foundry connection'
$envFile = Join-Path $RepoRoot 'backend\assistant-service\.env'
$hasFoundry = (Test-Path $envFile) -and (Select-String -Path $envFile -Pattern '^\s*FOUNDRY_ENDPOINT\s*=\s*\S+' -Quiet)
if ($hasFoundry) {
    Push-Location (Join-Path $RepoRoot 'backend\assistant-service')
    Run { & $VenvPython -m assistant_service.llm.probe }
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) {
        Write-Host '  The model check failed (see the lines above). The app still starts and answers by quoting documents.' -ForegroundColor Yellow
    }
} else {
    Write-Host '  FOUNDRY_ENDPOINT is not set in backend\assistant-service\.env yet - skipped.' -ForegroundColor Yellow
    Write-Host '  The assistant works without it (it quotes the best document passage). Add it later and re-run this script.'
}

if (-not $NoStart) {
    Step 7 'Starting all services and both portals'
    & "$PSScriptRoot\start-all.ps1" -Frontend
    Start-Sleep -Seconds 8
    & "$PSScriptRoot\status.ps1"
} else { Step 7 'Start skipped (-NoStart)' }

Write-Host "`nSETUP COMPLETE" -ForegroundColor Green
Write-Host '  Client Portal : http://localhost:5173   (AI Assistant)'
Write-Host '  Admin Portal  : http://localhost:5174   (AI Knowledge Base, AI Knowledge Assistant)'
Write-Host '  API Gateway   : http://localhost:8000/docs'
Write-Host "  Log           : $log"
try { Stop-Transcript | Out-Null } catch { }
exit 0
