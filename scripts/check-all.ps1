<#
.SYNOPSIS
  Runs the same quality gates as CI: Ruff, Mypy, Bandit, pip-audit, all pytest suites (incl. end-to-end), ESLint, TypeScript, Vitest, builds.
.DESCRIPTION
  Tests use the *_test databases from each service .env; they refuse to run against non-test databases.
  JUnit XML reports are written to reports\.
.EXAMPLE
  .\scripts\check-all.ps1
  .\scripts\check-all.ps1 -SkipFrontend
#>
[CmdletBinding()]
param([switch]$SkipFrontend, [switch]$SkipAudit)
. "$PSScriptRoot\services.ps1"; Assert-Venv; Set-Location $RepoRoot
$reports = Join-Path $RepoRoot 'reports'; New-Item -ItemType Directory -Force -Path $reports | Out-Null
$results = [ordered]@{}
function Gate($name, [scriptblock]$block) {
    Write-Host "`n==> $name" -ForegroundColor Cyan
    & $block
    $results[$name] = if ($LASTEXITCODE -eq 0) { 'PASS' } else { 'FAIL' }
}
Gate 'ruff lint'   { & $VenvPython -m ruff check backend libs scripts tests }
Gate 'ruff format' { & $VenvPython -m ruff format --check backend libs scripts tests }
Gate 'mypy common' { & $VenvPython -m mypy libs/insureflow-common/insureflow_common }
foreach ($s in $Services) {
    Gate "mypy $($s.Name)" { Push-Location "backend/$($s.Name)"; & $VenvPython -m mypy $s.Package --config-file ../../pyproject.toml; Pop-Location }
}
Gate 'bandit' { & $VenvPython -m bandit -q -c pyproject.toml -r backend libs scripts -ll }
if (-not $SkipAudit) {
    Gate 'pip-audit' {
        Get-Content backend/*/requirements.txt | Where-Object { $_ -notmatch '^(-e|#)' -and $_.Trim() } | Sort-Object -Unique | Set-Content "$reports\all-requirements.txt"
        & $VenvPython -m pip_audit -r "$reports\all-requirements.txt"
    }
}
Gate 'pytest common' { Push-Location libs/insureflow-common; & $VenvPython -m pytest --junitxml "$reports\common.xml"; Pop-Location }
foreach ($s in $Services) {
    Gate "pytest $($s.Name)" { Push-Location "backend/$($s.Name)"; & $VenvPython -m pytest --junitxml "$reports\$($s.Name).xml"; Pop-Location }
}
Gate 'pytest e2e' { Push-Location tests; & $VenvPython -m pytest --junitxml "$reports\e2e.xml"; Pop-Location }
if (-not $SkipFrontend) {
    foreach ($app in 'client-portal', 'admin-portal') {
        Push-Location "frontend/$app"
        Gate "$app lint"      { npm run lint --silent }
        Gate "$app typecheck" { npm run typecheck --silent }
        Gate "$app test"      { npm test --silent }
        Gate "$app build"     { npm run build --silent }
        Pop-Location
    }
}
Write-Host "`nSummary" -ForegroundColor Cyan
$results.GetEnumerator() | ForEach-Object { Write-Host ("  {0,-32} {1}" -f $_.Key, $_.Value) -ForegroundColor $(if ($_.Value -eq 'PASS') { 'Green' } else { 'Red' }) }
if ($results.Values -contains 'FAIL') { exit 1 } else { exit 0 }
