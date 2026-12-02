<# Seeds synthetic plans and demo accounts. Idempotent. Passwords go to var\demo-credentials.txt (git-ignored). #>
. "$PSScriptRoot\services.ps1"; Assert-Venv; Set-Location $RepoRoot
& $VenvPython scripts\devtool.py seed
exit $LASTEXITCODE
