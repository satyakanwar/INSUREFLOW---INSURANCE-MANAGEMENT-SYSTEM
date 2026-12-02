<#
.SYNOPSIS
  Stop only the processes that start-all.ps1 started (tracked in var\run\*.pid). Never kills anything else.
#>
[CmdletBinding()]
param()
. "$PSScriptRoot\services.ps1"
$runDir = Join-Path $RepoRoot 'var\run'
if (-not (Test-Path $runDir)) { Write-Host 'Nothing to stop.'; exit 0 }
Get-ChildItem $runDir -Filter *.pid | ForEach-Object {
    $procId = (Get-Content $_.FullName | Select-Object -First 1).Trim()
    $name = $_.BaseName
    if ($procId -and (Get-Process -Id $procId -ErrorAction SilentlyContinue)) {
        # /T stops the uvicorn reloader's child process too
        taskkill /PID $procId /T /F | Out-Null
        Write-Host "stopped $name (pid $procId)" -ForegroundColor Green
    } else {
        Write-Host "not running: $name" -ForegroundColor DarkGray
    }
    Remove-Item $_.FullName -Force
}
