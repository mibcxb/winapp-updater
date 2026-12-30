param(
    [string]$HostName = "mibcxb",
    [string]$RemoteDir = "/opt/winapp-updater/build/public/download",
    [string]$RemoteSiteRoot = "",
    [string]$RemoteTempDir = "",
    [string]$IdentityFile = "",
    [string]$SetupPath = "",
    [string]$PortablePath = "",
    [string]$SiteRepo = "",
    [switch]$SkipSiteUpdate,
    [switch]$UpdateSiteOnly,
    [switch]$DryRun,
    [switch]$AllowSelfSigned
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Client = Join-Path $Root "client"
$PinnedPublisherThumbprint = "3731ECF94DFD8EEC367B484BC4F75E38855830B9"

if (-not $RemoteSiteRoot) {
    $trimmedRemoteDir = $RemoteDir.TrimEnd("/")
    $slash = $trimmedRemoteDir.LastIndexOf("/")
    if ($slash -le 0) {
        throw "Cannot derive RemoteSiteRoot from RemoteDir '$RemoteDir'; pass -RemoteSiteRoot explicitly."
    }
    $RemoteSiteRoot = $trimmedRemoteDir.Substring(0, $slash)
}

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

function ConvertTo-BashSingleQuoted {
    param([string]$Value)
    $escaped = $Value.Replace("'", "'\''")
    return "'$escaped'"
}

function ConvertTo-NormalizedRemotePath {
    param([string]$Path)
    $trimmed = $Path.Trim()
    if (-not $trimmed.StartsWith("/")) {
        throw "Remote path must be an absolute POSIX path: $Path"
    }
    $segments = New-Object System.Collections.Generic.List[string]
    foreach ($segment in $trimmed.Split("/")) {
        if ($segment -eq "" -or $segment -eq ".") { continue }
        if ($segment -eq "..") {
            if ($segments.Count -gt 0) {
                $segments.RemoveAt($segments.Count - 1)
            }
            continue
        }
        $segments.Add($segment)
    }
    return "/" + ($segments -join "/")
}

function Assert-RemoteTempDirOutsideWebroot {
    param([string]$TempDir, [string]$SiteRoot)
    if (-not $TempDir) { return }
    $normalizedTemp = ConvertTo-NormalizedRemotePath $TempDir
    $normalizedSite = ConvertTo-NormalizedRemotePath $SiteRoot
    $sitePrefix = $normalizedSite.TrimEnd("/") + "/"
    if ($normalizedTemp -eq $normalizedSite -or $normalizedTemp.StartsWith($sitePrefix, [StringComparison]::Ordinal)) {
        throw "RemoteTempDir '$TempDir' must be outside the webroot '$SiteRoot'."
    }
}

function Invoke-SignatureVerification {
    $verifyScript = Join-Path $PSScriptRoot "verify-signatures.ps1"
    if (-not (Test-Path -LiteralPath $verifyScript)) {
        throw "Missing signature verification script: $verifyScript"
    }
    $verifyArgs = @(
        "-Path", $SetupPath, $PortablePath,
        "-Thumbprint", $PinnedPublisherThumbprint
    )
    if ($AllowSelfSigned) {
        $verifyArgs += "-AllowSelfSigned"
    }
    $shell = Get-Command powershell -ErrorAction SilentlyContinue
    if (-not $shell) {
        $shell = Get-Command pwsh -ErrorAction SilentlyContinue
    }
    if (-not $shell) {
        throw "PowerShell executable not found; cannot verify signatures."
    }
    Write-Host "Verifying artifact signatures with pinned publisher thumbprint $PinnedPublisherThumbprint ..."
    & $shell.Source -NoProfile -ExecutionPolicy Bypass -File $verifyScript @verifyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Signature verification failed (exit code $LASTEXITCODE). Refusing to upload."
    }
}

function New-FileBackup {
    param([string]$Path)
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        return @{
            Path = $Path
            Exists = $true
            Bytes = [IO.File]::ReadAllBytes($Path)
        }
    }
    return @{ Path = $Path; Exists = $false; Bytes = $null }
}

function Restore-FileBackup {
    param($Backup)
    if ($Backup.Exists) {
        [IO.File]::WriteAllBytes($Backup.Path, $Backup.Bytes)
    } elseif (Test-Path -LiteralPath $Backup.Path) {
        Remove-Item -LiteralPath $Backup.Path -Force
    }
}

function Find-SiteRepo {
    $candidates = @()
    if ($SiteRepo) {
        $candidates += $SiteRepo
    } else {
        $candidates += @(
            (Join-Path $Root "..\apps.mibcxb.org"),
            (Join-Path $Root "..\..\apps.mibcxb.org"),
            (Join-Path $Root "..\..\..\apps.mibcxb.org")
        )
    }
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

function Assert-SiteMetadata {
    param(
        [string]$Repo,
        [string]$SetupName,
        [string]$PortableName,
        [string]$SetupSha,
        [string]$PortableSha,
        [string]$SetupSize,
        [string]$PortableSize
    )
    $releasePath = Join-Path $Repo "download\release.json"
    $release = [IO.File]::ReadAllText($releasePath) | ConvertFrom-Json
    if ($release.setupName -ne $SetupName) { throw "release.json setupName mismatch." }
    if ($release.portableName -ne $PortableName) { throw "release.json portableName mismatch." }
    if ($release.sha256 -ne $SetupSha) { throw "release.json sha256 mismatch." }
    if ($release.portableSha256 -ne $PortableSha) { throw "release.json portableSha256 mismatch." }
    if ($release.size -ne $SetupSize) { throw "release.json size mismatch." }
    if ($release.portableSize -ne $PortableSize) { throw "release.json portableSize mismatch." }

    $pagePath = Join-Path $Repo "WinappUpdater\index.html"
    if (-not (Test-Path -LiteralPath $pagePath -PathType Leaf)) {
        throw "Missing rendered download page: $pagePath"
    }
    $page = [IO.File]::ReadAllText($pagePath)
    if ($page -match "__[A-Z0-9_]+__") {
        throw "Rendered download page still contains unresolved placeholders: $pagePath"
    }
    foreach ($needle in @(
        "/download/$SetupName",
        "/download/$PortableName",
        $SetupSha,
        $PortableSha,
        $SetupSize,
        $PortableSize
    )) {
        if ($page.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
            throw "Rendered download page is missing expected value '$needle': $pagePath"
        }
    }
    $downloadIndex = Join-Path $Repo "download\index.html"
    if (-not (Test-Path -LiteralPath $downloadIndex -PathType Leaf)) {
        throw "Missing download/index.html: $downloadIndex"
    }
    Write-Host "Verified site metadata and rendered download page in $Repo"
}

function Update-SiteRelease {
    if ($SkipSiteUpdate) {
        Write-Host "Skipped apps.mibcxb.org metadata update (-SkipSiteUpdate)."
        return $null
    }
    $repo = Find-SiteRepo
    if (-not $repo) {
        throw "apps.mibcxb.org repo not found. Pass -SiteRepo <path> to update release.json and the download page, or pass -SkipSiteUpdate explicitly to upload artifacts only."
    }
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw "node was not found; cannot render WinappUpdater/index.html."
    }

    $releasePath = Join-Path $repo "download\release.json"
    $pagePath = Join-Path $repo "WinappUpdater\index.html"
    $downloadIndexPath = Join-Path $repo "download\index.html"
    $backups = @(
        (New-FileBackup $releasePath),
        (New-FileBackup $pagePath)
    )

    try {
        $release = [ordered]@{}
        if (Test-Path -LiteralPath $releasePath) {
            $existing = [IO.File]::ReadAllText($releasePath) | ConvertFrom-Json
            foreach ($property in $existing.PSObject.Properties) {
                $release[$property.Name] = $property.Value
            }
        }
        $setupItem = Get-Item -LiteralPath $SetupPath
        $portableItem = Get-Item -LiteralPath $PortablePath
        $setupSha = Get-Sha256 $SetupPath
        $portableSha = Get-Sha256 $PortablePath
        $setupSize = Format-Size $setupItem.Length
        $portableSize = Format-Size $portableItem.Length

        $release["size"] = $setupSize
        $release["buildDate"] = $setupItem.LastWriteTime.ToString("yyyy-MM-dd")
        $release["sha256"] = $setupSha
        $release["portableSize"] = $portableSize
        $release["portableSha256"] = $portableSha
        $release["setupName"] = $setupItem.Name
        $release["portableName"] = $portableItem.Name

        $jsonText = ($release | ConvertTo-Json -Depth 4) + "`n"
        $existingText = if (Test-Path -LiteralPath $releasePath) {
            [IO.File]::ReadAllText($releasePath)
        } else {
            ""
        }
        if ($existingText -ne $jsonText) {
            Write-Utf8NoBom -Path $releasePath -Content $jsonText
            Write-Host "Updated: $releasePath"
        } else {
            Write-Host "Unchanged: $releasePath"
        }

        Push-Location -LiteralPath $repo
        try {
            & node "scripts/render-winapp.mjs"
            if ($LASTEXITCODE -ne 0) {
                throw "node scripts/render-winapp.mjs failed with exit code $LASTEXITCODE."
            }
        } finally {
            Pop-Location
        }

        Assert-SiteMetadata -Repo $repo -SetupName $setupItem.Name -PortableName $portableItem.Name `
            -SetupSha $setupSha -PortableSha $portableSha -SetupSize $setupSize -PortableSize $portableSize

        return @{
            Repo = $repo
            ReleasePath = $releasePath
            PagePath = $pagePath
            DownloadIndexPath = $downloadIndexPath
            Backups = $backups
        }
    } catch {
        foreach ($backup in $backups) {
            Restore-FileBackup $backup
        }
        throw
    }
}

Assert-RemoteTempDirOutsideWebroot -TempDir $RemoteTempDir -SiteRoot $RemoteSiteRoot

if (-not $DryRun -and -not (Test-Path -LiteralPath $IdentityFile)) {
    throw "SSH identity file not found: $IdentityFile"
}

# Signature verification is mandatory for every mode that touches release data.
Invoke-SignatureVerification

$setupItem = Get-Item -LiteralPath $SetupPath
$portableItem = Get-Item -LiteralPath $PortablePath
$setupSha = Get-Sha256 $SetupPath
$portableSha = Get-Sha256 $PortablePath
$noticeSha = Get-Sha256 (Join-Path $Root "THIRD-PARTY-NOTICES.txt")
$sumText = @(
    "$($setupSha.ToLowerInvariant())  $($setupItem.Name)",
    "$($portableSha.ToLowerInvariant())  $($portableItem.Name)",
    "$($noticeSha.ToLowerInvariant())  THIRD-PARTY-NOTICES.txt"
) -join "`n"
$sumText += "`n"

if ($UpdateSiteOnly) {
    Update-SiteRelease | Out-Null
    return
}

if ($DryRun) {
    $drySiteRepo = $null
    if (-not $SkipSiteUpdate) {
        $drySiteRepo = Find-SiteRepo
        if (-not $drySiteRepo) {
            throw "apps.mibcxb.org repo not found. Pass -SiteRepo <path>, or pass -SkipSiteUpdate explicitly to dry-run artifact upload without site metadata sync."
        }
    }
    Write-Host "Dry run; signatures verified, no files uploaded and no site files changed."
    Write-Host "Target: ${HostName}:${RemoteDir}/"
    Write-Host ""
    Write-Host "SHA256SUMS.txt content:"
    Write-Host $sumText.TrimEnd()
    Write-Host ""
    Write-Host "Files to upload:"
    $dryFiles = @(
        $SetupPath,
        $PortablePath,
        (Join-Path $Root "THIRD-PARTY-NOTICES.txt"),
        (Join-Path $Root "LICENSE-MIT"),
        (Join-Path $Root "LICENSE-APACHE"),
        (Join-Path $Root "NOTICE")
    )
    foreach ($path in $dryFiles) {
        $item = Get-Item -LiteralPath $path
        Write-Host "  $($item.Name)"
        Write-Host "    file:   $path"
        Write-Host "    bytes:  $($item.Length)"
        Write-Host "    sha256: $(Get-Sha256 $path)"
    }
    Write-Host "  LICENSES/ (directory)"
    Write-Host "  SHA256SUMS.txt (remote: ${RemoteDir}/SHA256SUMS.txt)"
    if ($drySiteRepo) {
        Write-Host ""
        Write-Host "Site files that would be updated/synced:"
        Write-Host "  $drySiteRepo\download\release.json -> ${RemoteDir}/release.json"
        Write-Host "  $drySiteRepo\WinappUpdater\index.html -> ${RemoteSiteRoot}/WinappUpdater/index.html"
        Write-Host "  $drySiteRepo\download\index.html -> ${RemoteDir}/index.html"
    } elseif (-not $SkipSiteUpdate) {
        throw "apps.mibcxb.org repo not found. Pass -SiteRepo <path>, or pass -SkipSiteUpdate explicitly."
    }
    return
}

function Invoke-Remote {
    param([string[]]$Arguments)
    & ssh -i $IdentityFile @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "ssh failed with exit code $LASTEXITCODE."
    }
}

function Invoke-RemoteScript {
    param([string]$Script)
    $normalized = $Script.Replace("`r`n", "`n").Replace("`r", "`n")
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($normalized))
    Invoke-Remote @($HostName, "echo $encoded | base64 -d | bash -s")
}

function Invoke-Copy {
    param([string[]]$Arguments)
    & scp -i $IdentityFile @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "scp failed with exit code $LASTEXITCODE."
    }
}

function Get-RemoteStageScript {
    param([object[]]$Items, [string]$Stage, [string]$Backup)
    $keys = ($Items | ForEach-Object { ConvertTo-BashSingleQuoted $_.Key }) -join " "
    $targets = ($Items | ForEach-Object { ConvertTo-BashSingleQuoted $_.TargetPath }) -join " "
    $template = @'
set -eu
stage=__STAGE__
backup=__BACKUP__
keys=( __KEYS__ )
targets=( __TARGETS__ )
promoted=0
rollback() {
  local i=$((promoted - 1))
  while [ "$i" -ge 0 ]; do
    local key="${keys[$i]}"
    local target="${targets[$i]}"
    if [ -e "$backup/$key" ]; then
      rm -rf "$target"
      mkdir -p "${target%/*}"
      mv "$backup/$key" "$target"
    else
      rm -rf "$target"
    fi
    i=$((i - 1))
  done
  rm -rf "$stage" "$backup"
}
trap 'rc=$?; trap - ERR; rollback || true; exit $rc' ERR
mkdir -p "$backup"
for i in "${!keys[@]}"; do
  key="${keys[$i]}"
  target="${targets[$i]}"
  if [ -e "$target" ]; then
    cp -a "$target" "$backup/$key.tmp"
    mv "$backup/$key.tmp" "$backup/$key"
  fi
  promoted=$((i + 1))
  rm -rf "$target"
  mkdir -p "${target%/*}"
  mv "$stage/$key" "$target"
done
rm -rf "$stage" "$backup"
trap - ERR
'@
    $script = $template.Replace("__STAGE__", (ConvertTo-BashSingleQuoted $Stage))
    $script = $script.Replace("__BACKUP__", (ConvertTo-BashSingleQuoted $Backup))
    $script = $script.Replace("__KEYS__", $keys)
    return $script.Replace("__TARGETS__", $targets)
}

$localStage = Join-Path ([IO.Path]::GetTempPath()) ("winapp-deploy-" + [guid]::NewGuid().ToString("N"))
$siteState = $null
$remoteStage = ""
try {
    New-Item -ItemType Directory -Path $localStage | Out-Null
    $sumsPath = Join-Path $localStage "SHA256SUMS.txt"
    Write-Utf8NoBom -Path $sumsPath -Content $sumText

    $siteState = Update-SiteRelease

    $uploadItems = @(
        @{ Key = "setup"; LocalPath = $SetupPath; TargetPath = "$RemoteDir/$($setupItem.Name)"; Directory = $false }
        @{ Key = "portable"; LocalPath = $PortablePath; TargetPath = "$RemoteDir/$($portableItem.Name)"; Directory = $false }
        @{ Key = "notice_third_party"; LocalPath = (Join-Path $Root "THIRD-PARTY-NOTICES.txt"); TargetPath = "$RemoteDir/THIRD-PARTY-NOTICES.txt"; Directory = $false }
        @{ Key = "license_mit"; LocalPath = (Join-Path $Root "LICENSE-MIT"); TargetPath = "$RemoteDir/LICENSE-MIT"; Directory = $false }
        @{ Key = "license_apache"; LocalPath = (Join-Path $Root "LICENSE-APACHE"); TargetPath = "$RemoteDir/LICENSE-APACHE"; Directory = $false }
        @{ Key = "notice"; LocalPath = (Join-Path $Root "NOTICE"); TargetPath = "$RemoteDir/NOTICE"; Directory = $false }
        @{ Key = "licenses"; LocalPath = $licensesDir; TargetPath = "$RemoteDir/LICENSES"; Directory = $true }
        @{ Key = "sha256sums"; LocalPath = $sumsPath; TargetPath = "$RemoteDir/SHA256SUMS.txt"; Directory = $false }
    )
    if ($siteState) {
        $uploadItems += @{
            Key = "download_index"
            LocalPath = $siteState.DownloadIndexPath
            TargetPath = "$RemoteDir/index.html"
            Directory = $false
        }
        $uploadItems += @{
            Key = "release_json"
            LocalPath = $siteState.ReleasePath
            TargetPath = "$RemoteDir/release.json"
            Directory = $false
        }
        $uploadItems += @{
            Key = "winapp_page"
            LocalPath = $siteState.PagePath
            TargetPath = "$RemoteSiteRoot/WinappUpdater/index.html"
            Directory = $false
        }
    }

    $deployId = [guid]::NewGuid().ToString("N")
    $remoteTempBase = $RemoteTempDir
    if (-not $remoteTempBase) {
        $trimmedSiteRoot = $RemoteSiteRoot.TrimEnd('/')
        $siteSlash = $trimmedSiteRoot.LastIndexOf('/')
        if ($siteSlash -le 0) {
            throw "Cannot derive a remote temp directory outside the webroot from RemoteSiteRoot '$RemoteSiteRoot'. Pass -RemoteTempDir explicitly."
        }
        $remoteTempBase = $trimmedSiteRoot.Substring(0, $siteSlash)
    }
    $remoteTempBase = $remoteTempBase.TrimEnd('/')
    if (-not $remoteTempBase) {
        throw "RemoteTempDir must not be empty."
    }
    Assert-RemoteTempDirOutsideWebroot -TempDir $remoteTempBase -SiteRoot $RemoteSiteRoot
    $remoteStage = "$remoteTempBase/.winapp-deploy-stage-$deployId"
    $remoteBackup = "$remoteTempBase/.winapp-deploy-backup-$deployId"

    try {
        Invoke-RemoteScript "mkdir -p $(ConvertTo-BashSingleQuoted $remoteStage)"
        foreach ($item in $uploadItems) {
            if ($item.Directory) {
                Invoke-Copy @("-r", $item.LocalPath, "${HostName}:${remoteStage}/$($item.Key)")
            } else {
                Invoke-Copy @($item.LocalPath, "${HostName}:${remoteStage}/$($item.Key)")
            }
        }
        $promoteScript = Get-RemoteStageScript -Items $uploadItems -Stage $remoteStage -Backup $remoteBackup
        Invoke-RemoteScript $promoteScript
        $remoteStage = ""
    } catch {
        if ($remoteStage) {
            try {
                Invoke-RemoteScript "rm -rf $(ConvertTo-BashSingleQuoted $remoteStage) $(ConvertTo-BashSingleQuoted $remoteBackup)"
            } catch {
                Write-Warning "Failed to clean remote staging directory: $remoteStage"
            }
        }
        throw
    }

    Write-Host ""
    Write-Host "Uploaded download files (transactional):"
    foreach ($item in $uploadItems) {
        if ($item.Directory) {
            Write-Host "  $($item.TargetPath)/"
        } else {
            $file = Get-Item -LiteralPath $item.LocalPath
            Write-Host "  $($item.TargetPath)"
            Write-Host "    bytes:  $($file.Length)"
            Write-Host "    sha256: $(Get-Sha256 $item.LocalPath)"
        }
    }
    Write-Host ""
    Write-Host "Remote SHA256SUMS.txt and local site metadata were updated together."
} catch {
    if ($siteState -and $siteState.Backups) {
        foreach ($backup in $siteState.Backups) {
            Restore-FileBackup $backup
        }
        Write-Warning "Restored local apps.mibcxb.org metadata files after failure."
    }
    throw
} finally {
    Remove-Item -LiteralPath $localStage -Recurse -Force -ErrorAction SilentlyContinue
}
