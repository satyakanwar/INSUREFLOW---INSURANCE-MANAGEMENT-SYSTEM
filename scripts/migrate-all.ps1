<# Applies Alembic migrations (upgrade head) for every service. Never downgrades or drops. #>
. "$PSScriptRoot\services.ps1"; Assert-Venv; Set-Location $RepoRoot
& $VenvPython scripts\devtool.py migrate @args
exit $LASTEXITCODE
