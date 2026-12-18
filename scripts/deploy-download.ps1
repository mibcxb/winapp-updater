param(
    [string]$HostName = "mibcxb",
    [string]$RemoteDir = "/opt/winapp-updater/build/public/download",
    [string]$IdentityFile = "",
    [string]$SetupPath = "",
    [string]$PortablePath = "",
    [string]$SiteRepo = "",
    [switch]$SkipSiteUpdate,
    [switch]$UpdateSiteOnly,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Client = Join-Path $Root "client"

if (-not $IdentityFile) {
    $IdentityFile = Join-Path $env:USERPROFILE ".ssh\servers\mibcxb_deploy"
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

function Format-Size {
    param([long]$Bytes)
    return [string]::Format([Globalization.CultureInfo]::InvariantCulture, "{0:0.0} MB", ($Bytes / 1MB))
}

function Get-Sha256 {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    [IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding($false)))
}

function Find-SiteRepo {
    $candidates = @()
    if ($SiteRepo) {
        $candidates += $SiteRepo
    }
    $candidates += @(
        (Join-Path $Root "..\apps.mibcxb.org"),
        (Join-Path $Root "..\..\apps.mibcxb.org"),
        (Join-Path $Root "..\..\..\apps.mibcxb.org")
    )
    foreach ($candidate in $candidates) {
        if (-not $candidate) { continue }
        $full = [IO.Path]::GetFullPath($candidate)
        if (Test-Path -LiteralPath (Join-Path $full "scripts\render-winapp.mjs")) {
            return $full
        }
    }
    if ($SiteRepo) {
        throw "apps.mibcxb.org repo not found at SiteRepo: $SiteRepo"
    }
    return $null
}

function Update-SiteRelease {
    if ($SkipSiteUpdate) {
        Write-Host "Skipped apps.mibcxb.org metadata update (-SkipSiteUpdate)."
        return
    }
    $repo = Find-SiteRepo
    if (-not $repo) {
        Write-Warning "apps.mibcxb.org repo not found; update download/release.json and run render-winapp.mjs manually."
        return
    }
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw "node was not found; cannot render WinappUpdater/index.html."
    }

    $releasePath = Join-Path $repo "download\release.json"
    $release = [ordered]@{}
    if (Test-Path -LiteralPath $releasePath) {
        $existing = [IO.File]::ReadAllText($releasePath) | ConvertFrom-Json
        foreach ($property in $existing.PSObject.Properties) {
            $release[$property.Name] = $property.Value
        }
    }
    $setupItem = Get-Item -LiteralPath $SetupPath
    $portableItem = Get-Item -LiteralPath $PortablePath
    $release["size"] = Format-Size $setupItem.Length
    $release["buildDate"] = $setupItem.LastWriteTime.ToString("yyyy-MM-dd")
    $release["sha256"] = Get-Sha256 $SetupPath
    $release["portableSize"] = Format-Size $portableItem.Length
    $release["portableSha256"] = Get-Sha256 $PortablePath

    $jsonText = ($release | ConvertTo-Json -Depth 4) + "`n"
    Write-Utf8NoBom -Path $releasePath -Content $jsonText

    Push-Location -LiteralPath $repo
    try {
        & node "scripts/render-winapp.mjs"
        if ($LASTEXITCODE -ne 0) {
            throw "node scripts/render-winapp.mjs failed with exit code $LASTEXITCODE."
        }
    } finally {
        Pop-Location
    }
    Write-Host ""
    Write-Host "Updated: $releasePath"
    Write-Host "Regenerated: $repo\WinappUpdater\index.html"
    Write-Host "Publish the page with: powershell -ExecutionPolicy Bypass -File `"$repo\scripts\deploy-pages.ps1`""
}

if ($UpdateSiteOnly) {
    Update-SiteRelease
    return
}

if (-not $DryRun -and -not (Test-Path -LiteralPath $IdentityFile)) {
    throw "SSH identity file not found: $IdentityFile"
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

if ($DryRun) {
    Write-Host "Dry run; no files uploaded and no site files changed."
    Write-Host "Target: ${HostName}:${RemoteDir}/"
    Write-Host ""
    Write-Host "Files to upload:"
    foreach ($path in @($SetupPath, $PortablePath)) {
        $item = Get-Item -LiteralPath $path
        Write-Host "  $($item.Name)"
        Write-Host "    file:   $path"
        Write-Host "    bytes:  $($item.Length)"
        Write-Host "    sha256: $(Get-Sha256 $path)"
    }
    Write-Host ""
    Write-Host "After upload, the script updates download/release.json and regenerates WinappUpdater/index.html in apps.mibcxb.org."
    return
}

Invoke-Remote @($HostName, "mkdir -p '$RemoteDir'")

Invoke-Copy @($SetupPath, $PortablePath, "${HostName}:${RemoteDir}/")
Invoke-Copy (@($noticeFiles) + @("${HostName}:${RemoteDir}/"))
Invoke-Copy @("-r", $licensesDir, "${HostName}:${RemoteDir}/")

Write-Host ""
Write-Host "Uploaded download files:"
foreach ($path in @($SetupPath, $PortablePath)) {
    $item = Get-Item -LiteralPath $path
    Write-Host "  $($item.Name)"
    Write-Host "    bytes:  $($item.Length)"
    Write-Host "    sha256: $(Get-Sha256 $path)"
}

Update-SiteRelease
