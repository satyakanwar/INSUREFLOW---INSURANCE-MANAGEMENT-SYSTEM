<#
.SYNOPSIS
  Read-only check that this Windows machine is ready for InsureFlow local development.
.DESCRIPTION
  Verifies tool versions, Windows services and port availability. Changes nothing.
  Usage:  .\scripts\check-env.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'
$script:failures = 0

function Write-Result([string]$Status, [string]$Name, [string]$Detail) {
    $color = switch ($Status) { 'OK' { 'Green' } 'WARN' { 'Yellow' } default { 'Red' } }
    Write-Host ("[{0,-4}] {1,-28} {2}" -f $Status, $Name, $Detail) -ForegroundColor $color
    if ($Status -eq 'FAIL') { $script:failures++ }
}

function Get-CommandOutput([string]$Exe, [string[]]$ArgList) {
    if (-not (Get-Command $Exe -ErrorAction SilentlyContinue)) { return $null }
    try { return (& $Exe @ArgList 2>&1 | Out-String).Trim() } catch { return $null }
}

Write-Host "`nInsureFlow environment check`n" -ForegroundColor Cyan

# --- Python 3.12 ---
$py = Get-CommandOutput 'py' @('-3.12', '--version')
if ($py -match 'Python 3\.12\.') { Write-Result 'OK' 'Python 3.12' $py }
else { Write-Result 'FAIL' 'Python 3.12' 'Not found via "py -3.12". Install Python 3.12 with the py launcher.' }

# --- Node 22 ---
$node = Get-CommandOutput 'node' @('-v')
if ($node -match '^v22\.') { Write-Result 'OK' 'Node.js 22' $node }
elseif ($node) { Write-Result 'FAIL' 'Node.js 22' "Found $node. Run: nvm install 22; nvm use 22" }
else { Write-Result 'FAIL' 'Node.js 22' 'node not found' }

$npm = Get-CommandOutput 'npm' @('-v')
if ($npm) { Write-Result 'OK' 'npm' $npm } else { Write-Result 'FAIL' 'npm' 'npm not found' }

# --- Git ---
$git = Get-CommandOutput 'git' @('--version')
if ($git) { Write-Result 'OK' 'Git' $git } else { Write-Result 'FAIL' 'Git' 'git not found' }

# --- VS Code CLI ---
$code = Get-CommandOutput 'code' @('--version')
if ($code) { Write-Result 'OK' 'VS Code CLI' (($code -split "`n")[0]) }
else { Write-Result 'WARN' 'VS Code CLI' '"code" not on PATH (optional, needed for extension install commands)' }

# --- PostgreSQL client + service ---
$psql = Get-CommandOutput 'psql' @('--version')
if ($psql) { Write-Result 'OK' 'psql' $psql }
else { Write-Result 'FAIL' 'psql' 'Not on PATH. Add C:\Program Files\PostgreSQL\<ver>\bin' }

$pgSvc = Get-Service -Name 'postgresql*' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($pgSvc -and $pgSvc.Status -eq 'Running') { Write-Result 'OK' 'PostgreSQL service' "$($pgSvc.Name) running" }
elseif ($pgSvc) { Write-Result 'FAIL' 'PostgreSQL service' "$($pgSvc.Name) is $($pgSvc.Status)" }
else { Write-Result 'FAIL' 'PostgreSQL service' 'No postgresql* Windows service found' }

# --- RabbitMQ service ---
$mqSvc = Get-Service -Name 'RabbitMQ' -ErrorAction SilentlyContinue
if ($mqSvc -and $mqSvc.Status -eq 'Running') { Write-Result 'OK' 'RabbitMQ service' 'running' }
elseif ($mqSvc) { Write-Result 'FAIL' 'RabbitMQ service' "status: $($mqSvc.Status)" }
else { Write-Result 'FAIL' 'RabbitMQ service' 'Not installed (install Erlang first, then RabbitMQ)' }

# --- Infra ports must be LISTENING ---
function Test-Listening([int]$Port) {
    [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}
foreach ($p in @(@{Port = 5432; Name = 'PostgreSQL :5432' }, @{Port = 5672; Name = 'RabbitMQ AMQP :5672' }, @{Port = 15672; Name = 'RabbitMQ UI :15672' })) {
    if (Test-Listening $p.Port) { Write-Result 'OK' $p.Name 'listening' }
    else {
        $hint = if ($p.Port -eq 15672) { 'Run: rabbitmq-plugins enable rabbitmq_management' } else { 'Not listening' }
        Write-Result 'FAIL' $p.Name $hint
    }
}

# --- App ports must be FREE (warn only: maybe InsureFlow is already running) ---
$appPorts = @(5173, 5174) + (8000..8011)
$busy = @()
foreach ($port in $appPorts) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($conn) {
        $proc = Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
        $busy += "$port ($($proc.ProcessName) pid $($conn.OwningProcess))"
    }
}
if ($busy.Count -eq 0) { Write-Result 'OK' 'App ports 5173-5174,8000-8011' 'all free' }
else { Write-Result 'WARN' 'App ports in use' ($busy -join ', ') }

# --- Long paths ---
$lp = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' -Name LongPathsEnabled -ErrorAction SilentlyContinue).LongPathsEnabled
if ($lp -eq 1) { Write-Result 'OK' 'Windows long paths' 'enabled' }
else { Write-Result 'WARN' 'Windows long paths' 'disabled (see DEVELOPMENT_GUIDE.md section 1)' }

# --- Execution policy ---
$ep = Get-ExecutionPolicy -Scope CurrentUser
if ($ep -in @('RemoteSigned', 'Unrestricted', 'Bypass')) { Write-Result 'OK' 'Execution policy' "$ep" }
else { Write-Result 'WARN' 'Execution policy' "$ep (venv activation may fail)" }

Write-Host ""
if ($script:failures -eq 0) {
    Write-Host "All required checks passed." -ForegroundColor Green
    exit 0
}
else {
    Write-Host "$($script:failures) required check(s) failed. See DEVELOPMENT_GUIDE.md section 13." -ForegroundColor Red
    exit 1
}
