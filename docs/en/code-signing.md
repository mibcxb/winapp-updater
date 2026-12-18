# Windows Client Code Signing

**Language:** [中文](../代码签名.md) · [English](code-signing.md)

This document explains how to Authenticode-sign the Winapp Updater Windows client, and how to apply for a code signing certificate (PFX).

The repository already has the signing workflow configured, but **this machine does not yet have a code signing certificate**, so the current installers are still unsigned.

## 1. First, Determine Which Certificate You Need

What you need is a **Code Signing Certificate**, not an SSL/TLS certificate.

| Type | Suitable for | Description |
|---|---|---|
| OV Code Signing | Individuals / small teams | Lower price, verifies organization or individual identity; new certificates must build up SmartScreen reputation |
| EV Code Signing | Enterprises / commercial distribution | Stricter verification, higher price; no longer automatically bypasses SmartScreen after 2024 |

> Important: Since 2023-06-01, the CA/B Forum requires code signing private keys to be stored in a hardware token or cloud HSM. Many CAs no longer issue exportable PFX files directly, but instead provide a USB Token or a cloud signing service. Ask about the delivery format before ordering.

## 2. Application Process

### 2.1 Prepare Materials

Individual applications usually require:

- ID card or passport
- Proof of contact address (required by some CAs)
- A phone number you can answer
- A frequently used email address
- Sometimes video verification or notarization

Enterprise applications additionally require:

- Business license / registration certificate
- Company phone number and address
- Authorized contact information

### 2.2 Choose a CA and Place an Order

Common providers (compare prices and review requirements yourself):

- DigiCert
- Sectigo
- SSL.com
- Certum
- GlobalSign

Search keywords: `OV code signing certificate individual` or `EV code signing certificate`.

When ordering, confirm:

1. It is a **Code Signing** product, not SSL.
2. Whether the delivery format is **PFX**, **USB Token**, or **cloud signing**.
3. Whether **RFC 3161 timestamps** are supported, and what the timestamp URL is.
4. What name the certificate Subject will display; the installer's UAC / SmartScreen will show it.
5. Whether individual applications are supported, and what identity materials are required.

### 2.3 Complete Identity Verification

The CA usually will:

- Send an email requesting that you upload identity documents
- Call the registered phone number for verification
- Verify company registration information (enterprise certificates)
- Require video witnessing or notarization (some countries/products)

Review times range from 1 business day to 1-2 weeks.

### 2.4 Receive the Certificate

#### Case A: The CA Gives You a PFX

The PFX must contain the private key. A `.cer` file alone cannot be used for signing.

First confirm the PFX password, then import it on this machine:

```powershell
$pwd = Read-Host -AsSecureString "PFX password"
Import-PfxCertificate `
  -FilePath .\codesign.pfx `
  -CertStoreLocation Cert:\CurrentUser\My `
  -Password $pwd
```

Do not write the PFX password into scripts, the repository, or chat logs.

View the certificate and thumbprint:

```powershell
Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert |
  Select-Object Subject, Thumbprint, NotBefore, NotAfter, HasPrivateKey
```

Copy the `Thumbprint`; it will be used later during the build.

#### Case B: The CA Gives You a USB Token

After installing the vendor driver, the certificate appears in `Cert:\CurrentUser\My`, and the private key is in the Token.

Just use the same `Thumbprint`; `signtool` will call the Token's cryptographic service provider.

#### Case C: Cloud Signing / HSM

For example, DigiCert KeyLocker, SSL.com eSigner, Azure Trusted Signing.

These cannot use `certificateThumbprint` alone; you need to configure Tauri's `signCommand` to call the vendor CLI. See:

<https://v2.tauri.app/distribute/sign/windows/>

## 3. Build a Signed Version

After importing the certificate, run the following in the repository root:

```powershell
$env:WINAPP_CATALOG_URL = "https://apps.mibcxb.org/current/index.json"

powershell -ExecutionPolicy Bypass -File scripts\build-signed.ps1 `
  -Thumbprint "YOUR_CERT_THUMBPRINT"
```

If the timestamp URL provided by the CA is not DigiCert:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-signed.ps1 `
  -Thumbprint "YOUR_CERT_THUMBPRINT" `
  -TimestampUrl "https://YOUR_CA_TIMESTAMP_URL"
```

> DigiCert's Authenticode timestamp URL is `http://timestamp.digicert.com`. If `signtool` reports `Invalid Timestamp URL`, use the RFC 3161 address from your CA's documentation; do not force HTTPS.

The script will:

1. Find the certificate in `Cert:\CurrentUser\My` and confirm that it has a private key and has not expired.
2. Generate a temporary Tauri signing configuration using SHA-256 and an RFC 3161 timestamp.
3. Build the NSIS installer.
4. Verify the installer signature; for a self-signed certificate, `-AllowSelfSigned` relaxes the certificate-chain trust check.
5. Build the portable ZIP, then sign and verify the `winapp-updater.exe` inside it separately.

> The ZIP file itself cannot be Authenticode-signed; what is signed is the EXE inside the ZIP.

## 4. Verify Signatures

```powershell
powershell -ExecutionPolicy Bypass -File scripts\verify-signatures.ps1 `
  -Thumbprint "YOUR_CERT_THUMBPRINT"
```

The script checks:

- `winapp-updater_<version>_x64-setup.exe`
- `winapp-updater.exe` inside the portable ZIP

`client.exe` is an intermediate build artifact and is not verified as a release file.

In addition to the signature status having to be `Valid`, the script also requires by default:

- An RFC 3161 timestamp countersignature is present
- The signing certificate thumbprint matches `-Thumbprint` (must be passed when releasing)

Only when checking a development build locally and a timestamp is genuinely unnecessary may you add `-AllowMissingTimestamp`.

Expected output:

```text
Valid  ...\client.exe
  signer:    CN=..., O=..., ...
  thumbprint:...
  timestamp:...
```

If the status is `NotSigned`, `HashMismatch`, or `UnknownError`, do not publish.

## 5. CI / GitHub Actions

Do not commit the PFX to the repository.

The release workflow `.github/workflows/release.yml` is already configured to:

- Import the PFX from `secrets.WINDOWS_CERT_PFX_BASE64`
- Read the PFX password from `secrets.WINDOWS_CERT_PASSWORD`
- Fail directly when the certificate is missing, so unsigned files are never published
- Call `scripts\build-signed.ps1 -Thumbprint ... -AllowSelfSigned` to build and sign
- Call `scripts\verify-signatures.ps1 -Thumbprint ... -AllowSelfSigned` to enforce certificate and timestamp verification; `-AllowSelfSigned` only relaxes self-signed certificate-chain trust and still requires a valid signature, matching thumbprint, and RFC 3161 timestamp
- Generate `SHA256SUMS.txt`
- Attach the installer, portable ZIP, and checksums to the GitHub Release

Repository Secrets that need to be configured:

| Secret | Content |
|---|---|
| `CATALOG_KEYRING_JSON` | Contents of `client/src-tauri/keys.prod.json` |
| `WINDOWS_CERT_PFX_BASE64` | base64 of the PFX file |
| `WINDOWS_CERT_PASSWORD` | PFX password |

You also need to configure the repository Variable `CATALOG_URL`, with the value being the real HTTPS directory URL.

Generate base64:

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes(".\codesign.pfx"))
```

If the certificate is a USB Token or cloud signing, you need to switch to the corresponding `signCommand` workflow; you cannot rely on importing a PFX alone.

## 6. Self-Signing (Open Source / Personal Builds)

If you are only building for yourself and using it yourself, or distributing within a very small scope, you can use a self-signed code signing certificate. It adds a signature to the files, but it will not make other computers automatically trust you.

### 6.1 Create a Self-Signed Certificate

Run the following in Windows PowerShell:

```powershell
$cert = New-SelfSignedCertificate `
  -Type CodeSigningCert `
  -Subject "CN=Your Publisher Name, O=Your Organization" `
  -CertStoreLocation Cert:\CurrentUser\My `
  -KeyExportPolicy Exportable `
  -NotAfter (Get-Date).AddYears(3)

$cert.Thumbprint
```

`$cert.Thumbprint` is the thumbprint to use later during the build.

> If you plan to publish multiple applications, use a publisher or site name instead of an application name. For example: `CN=mibcxb.org, O=mibcxb, OU=Code Signing`. The certificate subject only affects the display name; it does not replace platform trust.

> If `New-SelfSignedCertificate` cannot be found in PowerShell 7, run it in Windows PowerShell 5.1 instead.

### 6.2 Build and Verify

If the certificate is already trusted by the current user under "Trusted Root Certification Authorities" and "Trusted Publishers", build directly:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-signed.ps1 `
  -Thumbprint $cert.Thumbprint

powershell -ExecutionPolicy Bypass -File scripts\verify-signatures.ps1 `
  -Thumbprint $cert.Thumbprint
```

If the certificate is not yet trusted on this machine, the signature status will be `UnknownError`. In that case add `-AllowSelfSigned`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-signed.ps1 `
  -Thumbprint $cert.Thumbprint -AllowSelfSigned

powershell -ExecutionPolicy Bypass -File scripts\verify-signatures.ps1 `
  -Thumbprint $cert.Thumbprint -AllowSelfSigned
```

`-AllowSelfSigned` only relaxes the "untrusted certificate chain" check. Missing signatures, hash mismatches and signer thumbprint mismatches still fail.

To trust the certificate for the current Windows user only:

```powershell
certutil -user -addstore -f Root .\winapp-updater-selfsigned.cer
certutil -user -addstore -f TrustedPublisher .\winapp-updater-selfsigned.cer
```

This affects only the current Windows user and does not make other computers trust the certificate.

### 6.3 Distribute the Self-Signed Certificate

Other computers do not trust self-signed certificates by default. You need to export the public key certificate and let the other party decide whether to trust it:

```powershell
Export-Certificate -Cert $cert -FilePath .\winapp-updater-selfsigned.cer
```

The other party can:

- Only check the SHA-256 provided on the release page, without importing the certificate
- Import the `.cer` into "Trusted Root Certification Authorities" and "Trusted Publishers" (only if they trust the builder)

Do not send your private key, PFX, or private key password to anyone else.

### 6.4 Self-Signing Is Not the Same as Catalog Signing

The client trusts the built-in Ed25519 catalog public key, not the Windows code signing certificate. A self-signed build still needs its own catalog signing key, or must use an existing trusted catalog.

Generate your own catalog signing key:

```powershell
server\.venv\Scripts\python scripts\gen_keys.py `
  --out D:\secure\my-keys --key-id my-build-2026

server\.venv\Scripts\python scripts\gen_client_keyring.py `
  --public-file D:\secure\my-keys\public.b64 --key-id my-build-2026 `
  --out client\src-tauri\keys.prod.json
```

The server uses the corresponding private key:

```ini
SIGNING_KEY_ID=my-build-2026
SIGNING_KEY_B64=<contents of D:\secure\my-keys\private.b64>
```

Then rebuild the client. After changing the catalog key, old clients will not trust the new catalog, so you need to distribute the new client.

> The private key generated by `gen_keys.py` is, by default, only suitable for local use. Put the key directory in a controlled location and restrict the Windows ACL.

### 6.5 Clean Up Temporary Certificates

If you only need a temporary signature, you can remove it from the current user certificate store:

```powershell
Remove-Item "Cert:\CurrentUser\My\$($cert.Thumbprint)"
```

## 7. About SmartScreen

Signing does not mean warnings disappear immediately. New certificates need to build up reputation; Microsoft also removed the immediate exemption for EV certificates after 2024.

Therefore:

- The first release may still show "Unknown publisher" or a SmartScreen warning
- Keeping the same certificate and the same publisher name will gradually build up reputation
- You can submit the installer to Microsoft for false-positive/reputation review, but approval is not guaranteed
- For personal use, there is no need to buy an expensive EV certificate just to eliminate the warning

## 8. Security Considerations

- Keep the PFX and password only on controlled machines / in CI Secrets, and never commit them to Git
- Use a strong password; consider removing the PFX from the certificate store once you are done with it
- If a certificate is leaked, contact the CA immediately to revoke it
- Timestamps keep signatures valid after the certificate expires, so be sure to enable them
- Before signing, confirm that the release packages come from the correct commit and build output
