param(
    [string]$CatalogUrl = "https://apps.mibcxb.org/current/index.json"
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Client = Join-Path $Root "client"

$env:WINAPP_CATALOG_URL = $CatalogUrl

Push-Location $Client
try {
    npm run tauri build
    if ($LASTEXITCODE -ne 0) {
        throw "tauri build failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}

$version = (Get-Content (Join-Path $Client "package.json") -Raw | ConvertFrom-Json).version
$appPath = Join-Path $Client "src-tauri\target\release\client.exe"
$setupPath = Join-Path $Client "src-tauri\target\release\bundle\nsis\winapp-updater_${version}_x64-setup.exe"

if (-not (Test-Path -LiteralPath $setupPath)) {
    throw "Missing installer: $setupPath"
}

$portableName = "winapp-updater_${version}_x64-portable"
$stage = Join-Path $env:TEMP $portableName
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item $appPath (Join-Path $stage "winapp-updater.exe") -Force
New-Item -ItemType File -Path (Join-Path $stage "portable.flag") | Out-Null
Copy-Item (Join-Path $Root "scripts\portable-README.txt") (Join-Path $stage "README.txt") -Force
Copy-Item (Join-Path $Root "THIRD-PARTY-NOTICES.txt") (Join-Path $stage "THIRD-PARTY-NOTICES.txt") -Force
Copy-Item (Join-Path $Root "LICENSE-MIT") (Join-Path $stage "LICENSE-MIT") -Force
Copy-Item (Join-Path $Root "LICENSE-APACHE") (Join-Path $stage "LICENSE-APACHE") -Force
Copy-Item (Join-Path $Root "NOTICE") (Join-Path $stage "NOTICE") -Force
Copy-Item (Join-Path $Root "LICENSES") (Join-Path $stage "LICENSES") -Recurse -Force

$zipDir = Join-Path $Client "src-tauri\target\release\bundle\portable"
New-Item -ItemType Directory -Force -Path $zipDir | Out-Null
$zipPath = Join-Path $zipDir "${portableName}.zip"
Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zipPath -CompressionLevel Optimal -Force

Write-Host ""
Write-Host "Unsigned artifacts:"
foreach ($path in @($appPath, $setupPath, $zipPath)) {
    $item = Get-Item $path
    $hash = (Get-FileHash $path -Algorithm SHA256).Hash
    Write-Host "  $($item.FullName)"
    Write-Host "    bytes:  $($item.Length)"
    Write-Host "    sha256: $hash"
}
Write-Host ""
Write-Host "Next: upload these files with scripts\deploy-download.ps1 (it also updates download/release.json and WinappUpdater/index.html in the apps.mibcxb.org project), then publish pages with that repo's scripts\deploy-pages.ps1."
