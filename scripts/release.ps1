<#
.SYNOPSIS
  Build every InsureFlow image (one per microservice), push them to Docker Hub, and make the VM deploy bundle.

.DESCRIPTION
  1. docker login            (Docker Hub: asks for your username + an ACCESS TOKEN, stored by Docker's Windows
                              credential store - never in this repo)
  2. docker compose build    (14 images: 11 services, api-gateway, web (both portals), migrate)
                              each microservice uses its own backend/<service>/Dockerfile
  3. docker compose push     (to docker.io/<user>/<image>:<tag>)
  4. deploy-bundle\insureflow-deploy-<tag>.tgz : compose files + VM scripts only. NO .env, NO keys, NO source code.
  5. Optional: -VmHost user@ip copies the bundle to the VM with scp and runs vm-deploy.sh there.

  Secrets never go into an image: .dockerignore excludes every .env, var\, *.pem and *.key.
  The keys (Foundry, Blob, Search ...) live only in the .env next to docker-compose.yml (your PC or the VM).
  Use -AcrName instead of -DockerHubUser to push to Azure Container Registry.

.EXAMPLE
  .\scripts\release.ps1 -DockerHubUser yourname
  .\scripts\release.ps1 -DockerHubUser yourname -Tag v1.0.0 -VmHost azureuser@20.10.30.40
  .\scripts\release.ps1 -AcrName insureflowacr
#>
[CmdletBinding(DefaultParameterSetName = "DockerHub")]
param(
    [Parameter(Mandatory = $true, ParameterSetName = "DockerHub")][string]$DockerHubUser,
    [Parameter(Mandatory = $true, ParameterSetName = "Acr")][string]$AcrName,
    [string]$Tag = "",
    [string]$VmHost = "",
    [string]$VmDir = "/opt/insureflow",
    [switch]$SkipBuild,
    [switch]$AllowDirty
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Need($cmd, $hint) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "$cmd not found. $hint" }
}
function Run($exe, [string[]]$argv) {
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { throw "$exe $($argv -join ' ') failed (exit $LASTEXITCODE)" }
}

Need docker "Install Docker Desktop and start it."
if ($AcrName) { Need az "Install the Azure CLI: winget install Microsoft.AzureCLI, then run: az login" }
& docker info --format "{{.ServerVersion}}" *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker engine is not running. Start Docker Desktop and wait for 'Engine running'." }

# ---- Tag: git short SHA by default, so every release is traceable and rollback is 'use the previous tag' ----
if (-not $Tag) {
    Need git "Install Git or pass -Tag."
    $Tag = (git rev-parse --short HEAD).Trim()
    $dirty = git status --porcelain
    if ($dirty -and -not $AllowDirty) {
        throw "You have uncommitted changes, so the tag $Tag would not match the code. Commit first, or pass -AllowDirty (tag gets '-dirty')."
    }
    if ($dirty) { $Tag = "$Tag-dirty" }
}
$Registry = if ($AcrName) { "$AcrName.azurecr.io" } else { "docker.io/$($DockerHubUser.ToLower())" }
$env:REGISTRY = $Registry
$env:TAG = $Tag
Write-Host "Registry: $Registry   Tag: $Tag"

# Build only from the repo: refuse if the ignore file that keeps secrets out of images is missing.
if (-not (Test-Path (Join-Path $Root ".dockerignore"))) { throw ".dockerignore missing: refusing to build (it keeps .env files and keys out of the images)." }

# docker compose needs the ${VAR:?} values to be set, even just to build. Use throwaway values when there is no .env,
# so nothing real is needed on the build PC. They are NOT written into any image (build args do not use them).
$composeEnv = Join-Path $Root ".env"
$tempEnv = $null
if (-not (Test-Path $composeEnv)) {
    $tempEnv = Join-Path $env:TEMP "insureflow-build.env"
    $names = "POSTGRES_PASSWORD","RABBITMQ_PASSWORD","MOCK_PAYMENT_SECRET","DOWNLOAD_SIGNING_KEY","SERVICE_CLIENTS_JSON","GATEWAY_CLIENT_SECRET",
             "AUTH","CUSTOMER","PRODUCT","QUOTATION","POLICY","PAYMENT","CLAIMS","DOCUMENT","NOTIFICATION","AUDIT","ASSISTANT"
    $lines = foreach ($n in $names) {
        if ($n -match "_") { "$n=build-only" } else { "${n}_DB_PASSWORD=build-only"; "${n}_CLIENT_SECRET=build-only" }
    }
    [IO.File]::WriteAllLines($tempEnv, $lines)
    $envArgs = @("--env-file", $tempEnv)
} else {
    $envArgs = @()
}

try {
    # Images we build ourselves = services that have a build: section (postgres/rabbitmq come from Docker Hub on the VM).
    $json = (& docker compose @envArgs config --format json) -join "`n"   # join lines: Windows PowerShell 5.1 needs one string
    if ($LASTEXITCODE -ne 0) { throw "docker compose config failed" }
    $cfg = $json | ConvertFrom-Json
    $ours = @($cfg.services.PSObject.Properties | Where-Object { $_.Value.build } | ForEach-Object { $_.Name })
    Write-Host "Images: $($ours -join ', ')"

    if (-not $SkipBuild) {
        if ($AcrName) {
            Step "Signing in to $Registry with your Azure CLI account"
            Run az @("acr", "login", "--name", $AcrName)
        } else {
            Step "Signing in to Docker Hub as $DockerHubUser (password = an access token from hub.docker.com > Account settings > Personal access tokens)"
            Run docker @("login", "-u", $DockerHubUser)
        }

        Step "Building $($ours.Count) images (first build takes a while)"
        Run docker (@("compose") + $envArgs + @("build") + $ours)

        Step "Pushing to $Registry"
        Run docker (@("compose") + $envArgs + @("push") + $ours)
    }
} finally {
    if ($tempEnv) { Remove-Item $tempEnv -ErrorAction SilentlyContinue }
}

# ---- Deploy bundle: only what the VM needs to RUN the images (no source code, no secrets) ----
Step "Making the VM deploy bundle"
$bundleFiles = @(
    "docker-compose.yml",
    "docker-compose.prod.yml",
    ".env.example",
    "scripts/devtool.py",
    "infrastructure/docker/postgres-init.sh",
    "infrastructure/nginx/tls.conf.template",
    "infrastructure/scripts/backup.sh",
    "infrastructure/deploy/vm-deploy.sh",
    "infrastructure/deploy/vm-setup.sh"
)
$outDir = Join-Path $Root "deploy-bundle"
$stage = Join-Path $outDir "stage"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Force $stage | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)
foreach ($f in $bundleFiles) {
    $src = Join-Path $Root $f
    if (-not (Test-Path $src)) { throw "Bundle file missing: $f" }
    $dst = Join-Path $stage $f
    New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
    # Linux line endings (Git on Windows may have converted them to CRLF, which breaks bash scripts).
    $text = [IO.File]::ReadAllText($src) -replace "`r`n", "`n"
    [IO.File]::WriteAllText($dst, $text, $utf8)
}
$release = "REGISTRY=$Registry`nTAG=$Tag`n"
if ($AcrName) { $release += "ACR_NAME=$AcrName`n" }
[IO.File]::WriteAllText((Join-Path $stage "RELEASE"), $release, $utf8)
$bundle = Join-Path $outDir "insureflow-deploy-$Tag.tgz"
Run tar @("-czf", $bundle, "-C", $stage, ".")
Remove-Item $stage -Recurse -Force
Write-Host "Bundle: $bundle"

if ($VmHost) {
    Need scp "OpenSSH client is part of Windows 10/11 (Settings > Optional features)."
    Step "Copying the bundle to $VmHost and deploying $Tag"
    Run scp @($bundle, "${VmHost}:/tmp/insureflow-deploy.tgz")
    Run ssh @($VmHost, "sudo mkdir -p $VmDir && sudo chown `$USER $VmDir && tar -xzf /tmp/insureflow-deploy.tgz -C $VmDir && bash $VmDir/infrastructure/deploy/vm-deploy.sh $Tag")
} else {
    Write-Host "`nNext (on your PC):" -ForegroundColor Green
    Write-Host "  scp `"$bundle`" <user>@<vm-ip>:/tmp/insureflow-deploy.tgz"
    Write-Host "Then on the VM:"
    Write-Host "  tar -xzf /tmp/insureflow-deploy.tgz -C $VmDir && bash $VmDir/infrastructure/deploy/vm-deploy.sh $Tag"
}
