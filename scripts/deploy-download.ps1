param(
    [string]$HostName = "mibcxb",
    [string]$RemoteDir = "/opt/winapp-updater/build/public/download",
    [string]$IdentityFile = "",
    [string]$SetupPath = "",
    [string]$PortablePath = ""
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Client = Join-Path $Root "client"

if (-not $IdentityFile) {
    $IdentityFile = Join-Path $env:USERPROFILE ".ssh\servers\mibcxb_deploy"
}
if (-not (Test-Path -LiteralPath $IdentityFile)) {
    throw "SSH identity file not found: $IdentityFile"
}

$version = (Get-Content (Join-Path $Client "package.json") -Raw | ConvertFrom-Json).version
if (-not $SetupPath) {
    $SetupPath = Join-Path $Client "src-tauri\target\release\bundle\nsis\winapp-updater_${version}_x64-setup.exe"
}
if (-not $PortablePath) {
    $PortablePath = Join-Path $Client "src-tauri\target\release\bundle\portable\winapp-updater_${version}_x64-portable.zip"
}

foreach ($path in @($SetupPath, $PortablePath)) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "Missing artifact: $path"
    }
}

$noticeFiles = @(
    "THIRD-PARTY-NOTICES.txt",
    "LICENSE-MIT",
    "LICENSE-APACHE",
    "NOTICE"
) | ForEach-Object { Join-Path $Root $_ }

foreach ($path in $noticeFiles) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "Missing notice file: $path"
    }
}

$licensesDir = Join-Path $Root "LICENSES"
if (-not (Test-Path -LiteralPath $licensesDir)) {
    throw "Missing LICENSES directory: $licensesDir"
}

function Invoke-Remote {
    param([string[]]$Arguments)
    & ssh -i $IdentityFile @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "ssh failed with exit code $LASTEXITCODE."
    }
}

function Invoke-Copy {
    param([string[]]$Arguments)
    & scp -i $IdentityFile @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "scp failed with exit code $LASTEXITCODE."
    }
}

Invoke-Remote @($HostName, "mkdir -p '$RemoteDir'")

Invoke-Copy @($SetupPath, $PortablePath, "${HostName}:${RemoteDir}/")
Invoke-Copy (@($noticeFiles) + @("${HostName}:${RemoteDir}/"))
Invoke-Copy @("-r", $licensesDir, "${HostName}:${RemoteDir}/")

Write-Host ""
Write-Host "Uploaded download files:"
foreach ($path in @($SetupPath, $PortablePath)) {
    $item = Get-Item -LiteralPath $path
    $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
    Write-Host "  $($item.Name)"
    Write-Host "    bytes:  $($item.Length)"
    Write-Host "    sha256: $hash"
}
Write-Host ""
Write-Host "The download page is not uploaded by this script. Update the page in the apps.mibcxb.org project."
