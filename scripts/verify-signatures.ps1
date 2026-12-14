param(
    [string[]]$Path = @(),
    [string]$Thumbprint = "",
    [switch]$AllowMissingTimestamp,
    [switch]$AllowSelfSigned
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Client = Join-Path $Root "client"
$version = (Get-Content (Join-Path $Client "package.json") -Raw | ConvertFrom-Json).version

if ($Path.Count -eq 0) {
    $Path = @(
        (Join-Path $Client "src-tauri\target\release\bundle\nsis\winapp-updater_${version}_x64-setup.exe"),
        (Join-Path $Client "src-tauri\target\release\bundle\portable\winapp-updater_${version}_x64-portable.zip")
    )
}

$expectedThumbprint = ($Thumbprint -replace "\s", "").ToUpperInvariant()
$failed = $false
$tempDirs = @()

function Test-OneSignature {
    param([string]$FilePath)

    if (-not (Test-Path -LiteralPath $FilePath)) {
        Write-Host "MISSING  $FilePath"
        $script:failed = $true
        return
    }

    $signature = Get-AuthenticodeSignature -LiteralPath $FilePath
    $signer = if ($signature.SignerCertificate) { $signature.SignerCertificate.Subject } else { "none" }
    $thumbprint = if ($signature.SignerCertificate) { $signature.SignerCertificate.Thumbprint } else { "none" }
    $timestamp = if ($signature.TimeStamperCertificate) { $signature.TimeStamperCertificate.Subject } else { "none" }

    Write-Host "$($signature.Status)  $FilePath"
    Write-Host "  signer:    $signer"
    Write-Host "  thumbprint:$thumbprint"
    Write-Host "  timestamp: $timestamp"

    if ($AllowSelfSigned -and -not $expectedThumbprint) {
        Write-Host "  ERROR: -Thumbprint is required with -AllowSelfSigned"
        $script:failed = $true
    }

    $statusOk = $signature.Status -eq "Valid"
    if ($AllowSelfSigned -and $signature.Status -in @("UnknownError", "UntrustedRoot")) {
        $statusOk = $true
    }
    if (-not $statusOk) {
        $script:failed = $true
    } elseif ($signature.Status -ne "Valid") {
        Write-Host "  WARNING: certificate is not trusted on this machine (status: $($signature.Status))"
    }

    if (-not $signature.TimeStamperCertificate -and -not $AllowMissingTimestamp) {
        Write-Host "  ERROR: no timestamp countersignature"
        $script:failed = $true
    }

    if ($expectedThumbprint) {
        $actual = if ($signature.SignerCertificate) {
            ($signature.SignerCertificate.Thumbprint -replace "\s", "").ToUpperInvariant()
        } else {
            ""
        }
        if ($actual -ne $expectedThumbprint) {
            Write-Host "  ERROR: signer thumbprint does not match the expected certificate"
            $script:failed = $true
        }
    }
}

try {
    foreach ($item in $Path) {
        $resolved = (Resolve-Path -LiteralPath $item -ErrorAction SilentlyContinue)
        if (-not $resolved) {
            Write-Host "MISSING  $item"
            $failed = $true
            continue
        }
        $full = $resolved.Path

        if ($full.ToLowerInvariant().EndsWith(".zip")) {
            $temp = Join-Path $env:TEMP ("winapp-signature-check-" + [guid]::NewGuid().ToString("N"))
            New-Item -ItemType Directory -Path $temp | Out-Null
            $tempDirs += $temp
            Expand-Archive -LiteralPath $full -DestinationPath $temp -Force
            $exe = Get-ChildItem $temp -Recurse -Filter "winapp-updater.exe" | Select-Object -First 1
            if (-not $exe) {
                Write-Host "MISSING  winapp-updater.exe inside $full"
                $failed = $true
            } else {
                Test-OneSignature -FilePath $exe.FullName
            }
        } else {
            Test-OneSignature -FilePath $full
        }
    }
} finally {
    foreach ($dir in $tempDirs) {
        Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($failed) {
    Write-Host ""
    Write-Host "Signature verification failed."
    exit 1
}

Write-Host ""
Write-Host "All signatures are valid and timestamped."
