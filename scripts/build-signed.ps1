param(
    [string]$Thumbprint = "",
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [switch]$AllowSelfSigned
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Client = Join-Path $Root "client"

function Resolve-SigningCertificate {
    param([string]$RequestedThumbprint)

    $certs = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert -ErrorAction SilentlyContinue)
    if ($RequestedThumbprint) {
        $normalized = ($RequestedThumbprint -replace "\s", "").ToUpperInvariant()
        $cert = $certs | Where-Object {
            ($_.Thumbprint -replace "\s", "").ToUpperInvariant() -eq $normalized
        } | Select-Object -First 1
    } else {
        $cert = $certs |
            Where-Object { $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) } |
            Sort-Object NotAfter -Descending |
            Select-Object -First 1
    }

    if (-not $cert) {
        throw "No code signing certificate found in Cert:\CurrentUser\My. Import a PFX or pass -Thumbprint."
    }
    if (-not $cert.HasPrivateKey) {
        throw "Certificate $($cert.Thumbprint) has no private key."
    }
    if ($cert.NotAfter -le (Get-Date)) {
        throw "Certificate $($cert.Thumbprint) expired on $($cert.NotAfter)."
    }
    return $cert
}

function Assert-AuthenticodeValid {
    param([string]$FilePath, [string]$ExpectedThumbprint)

    if (-not (Test-Path -LiteralPath $FilePath)) {
        throw "Missing file: $FilePath"
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $FilePath
    $statusOk = $signature.Status -eq "Valid"
    if ($AllowSelfSigned -and $signature.Status -in @("UnknownError", "UntrustedRoot")) {
        $statusOk = $true
    }
    if (-not $statusOk) {
        $hint = if ($AllowSelfSigned) {
            ""
        } else {
            " For a self-signed certificate, trust the certificate on this machine or pass -AllowSelfSigned."
        }
        throw "Invalid signature on $FilePath (status: $($signature.Status)).$hint"
    }
    if ($ExpectedThumbprint) {
        $actual = if ($signature.SignerCertificate) {
            ($signature.SignerCertificate.Thumbprint -replace "\s", "").ToUpperInvariant()
        } else {
            ""
        }
        $expected = ($ExpectedThumbprint -replace "\s", "").ToUpperInvariant()
        if ($actual -ne $expected) {
            throw "Signer thumbprint mismatch on $FilePath (expected $expected, got $actual)."
        }
    }
    if ($signature.Status -ne "Valid") {
        Write-Warning "Signature on $FilePath is present but the certificate is not trusted on this machine (status: $($signature.Status))."
    }
    $subject = if ($signature.SignerCertificate) { $signature.SignerCertificate.Subject } else { "unknown" }
    Write-Host "Signed: $FilePath"
    Write-Host "  Signer: $subject"
}

$cert = Resolve-SigningCertificate -RequestedThumbprint $Thumbprint
Write-Host "Using certificate:"
Write-Host "  Subject:    $($cert.Subject)"
Write-Host "  Thumbprint: $($cert.Thumbprint)"
Write-Host "  Expires:    $($cert.NotAfter)"

$windowsConfig = [ordered]@{
    certificateThumbprint = $cert.Thumbprint
    digestAlgorithm       = "sha256"
}
if ($TimestampUrl) {
    $windowsConfig.timestampUrl = $TimestampUrl
    $windowsConfig.tsp = $true
}

$config = [ordered]@{
    bundle = [ordered]@{
        windows = $windowsConfig
    }
} | ConvertTo-Json -Depth 8

$tempConfig = Join-Path $env:TEMP ("winapp-signing-" + [guid]::NewGuid().ToString("N") + ".json")
[IO.File]::WriteAllText($tempConfig, $config, [Text.UTF8Encoding]::new($false))

try {
    if (-not $env:WINAPP_CATALOG_URL) {
        $env:WINAPP_CATALOG_URL = "https://apps.mibcxb.org/current/index.json"
    }

    Push-Location $Client
    try {
        npm run tauri build -- --config $tempConfig
        if ($LASTEXITCODE -ne 0) {
            throw "tauri build failed with exit code $LASTEXITCODE."
        }
    } finally {
        Pop-Location
    }
} finally {
    Remove-Item $tempConfig -Force -ErrorAction SilentlyContinue
}

$version = (Get-Content (Join-Path $Client "package.json") -Raw | ConvertFrom-Json).version
$appPath = Join-Path $Client "src-tauri\target\release\client.exe"
$setupPath = Join-Path $Client "src-tauri\target\release\bundle\nsis\winapp-updater_${version}_x64-setup.exe"

Assert-AuthenticodeValid -FilePath $setupPath -ExpectedThumbprint $cert.Thumbprint

$portableName = "winapp-updater_${version}_x64-portable"
$stage = Join-Path $env:TEMP $portableName
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item $appPath (Join-Path $stage "winapp-updater.exe") -Force
$portableExe = Join-Path $stage "winapp-updater.exe"
$portableSignature = Set-AuthenticodeSignature -FilePath $portableExe -Certificate $cert -HashAlgorithm SHA256 -TimestampServer $TimestampUrl
if ($portableSignature.Status -notin @("Valid", "UnknownError", "UntrustedRoot")) {
    throw "Failed to sign portable executable (status: $($portableSignature.Status))."
}
Assert-AuthenticodeValid -FilePath $portableExe -ExpectedThumbprint $cert.Thumbprint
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
Write-Host "Signed artifacts:"
foreach ($path in @($setupPath, $portableExe, $zipPath)) {
    $item = Get-Item $path
    $hash = (Get-FileHash $path -Algorithm SHA256).Hash
    Write-Host "  $($item.FullName)"
    Write-Host "    bytes:  $($item.Length)"
    Write-Host "    sha256: $hash"
}
Write-Host ""
Write-Host "Portable zip contains the signed winapp-updater.exe."
