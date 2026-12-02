<#
.SYNOPSIS
  One-time local setup on Windows (no Docker). Safe to re-run: it never drops databases or overwrites .env files.
.DESCRIPTION
  1. Creates .venv (Python 3.12) and installs backend + dev dependencies
  2. Installs both frontends (npm ci / npm install)
  3. Generates .env files, JWT keys and local secrets   (python scripts/devtool.py init-env)
  4. Creates per-service PostgreSQL roles + databases    (prompts for the postgres superuser password)
  5. Runs Alembic migrations for every service
  6. Seeds synthetic plans and demo accounts            (passwords written to var\demo-credentials.txt)
.EXAMPLE
  .\scripts\setup.ps1
  .\scripts\setup.ps1 -SkipFrontend -SkipSeed
#>
[CmdletBinding()]
param([switch]$SkipFrontend, [switch]$SkipDatabase, [switch]$SkipSeed)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\services.ps1"
Set-Location $RepoRoot

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

Step 'Python virtual environment'
if (-not (Test-Path $VenvPython)) { py -3.12 -m venv .venv }
& $VenvPython -m pip install --upgrade pip --quiet
& $VenvPython -m pip install -r requirements-dev.txt --quiet
foreach ($s in $Services) {
    Write-Host "  installing $($s.Name)"
    Push-Location (Join-Path $RepoRoot "backend\$($s.Name)")
    & $VenvPython -m pip install -r requirements.txt --quiet
    Pop-Location
}

if (-not $SkipFrontend) {
    foreach ($app in 'client-portal', 'admin-portal') {
        Step "npm install ($app)"
        Push-Location (Join-Path $RepoRoot "frontend\$app")
        if (Test-Path package-lock.json) { npm ci --no-audit --no-fund } else { npm install --no-audit --no-fund }
        Pop-Location
    }
}

Step 'Environment files, JWT keys and local secrets'
& $VenvPython scripts\devtool.py init-env

if (-not $SkipDatabase) {
    Step 'PostgreSQL roles and databases (you will be asked for the postgres password)'
    & $VenvPython scripts\devtool.py setup-db
    if ($LASTEXITCODE -ne 0) { throw 'Database setup failed' }
    Step 'Database migrations'
    & $VenvPython scripts\devtool.py migrate
    if ($LASTEXITCODE -ne 0) { throw 'Migrations failed' }
}

if (-not $SkipSeed -and -not $SkipDatabase) {
    Step 'Synthetic seed data'
    & $VenvPython scripts\devtool.py seed
}

Write-Host "`nSetup complete." -ForegroundColor Green
Write-Host 'Next: create the RabbitMQ user printed above (DEVELOPMENT_GUIDE.md section 6), then run .\scripts\start-all.ps1'
