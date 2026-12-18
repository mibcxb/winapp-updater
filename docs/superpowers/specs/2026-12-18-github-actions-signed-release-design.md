# GitHub Actions Signed Release Design

## Intent

Make the GitHub repository build and publish Winapp Updater Windows packages
automatically, using the existing self-signed publisher certificate until a
paid CA certificate is chosen.

## Approaches

1. **Full signed release (chosen)** — fix the failing CI checks, update the
   release workflow to verify the self-signed certificate, configure the
   required GitHub secrets/variables, and validate with a manual workflow run.
2. **Unsigned artifacts only** — build packages on GitHub without certificate
   secrets. Lower setup risk, but does not produce the signed packages users
   need.
3. **Fix CI only** — leave the release workflow unconfigured. Does not meet
   the goal of compiling release packages on GitHub.

## Design

- Fix client `cargo fmt` drift and server `ruff check` / `ruff format` drift
  so the repository's required checks can pass on GitHub.
- Release workflow passes `-AllowSelfSigned` to `build-signed.ps1` and
  `verify-signatures.ps1`. This only relaxes certificate-chain trust; signer
  thumbprint, file signature, hash integrity and RFC 3161 timestamp checks
  remain enforced.
- Configure repository secrets and variable through the GitHub API without
  printing secret values:
  - `CATALOG_KEYRING_JSON` = contents of `client/src-tauri/keys.prod.json`
  - `WINDOWS_CERT_PFX_BASE64` = base64 of the exported self-signed PFX
  - `WINDOWS_CERT_PASSWORD` = generated random password for that PFX
  - `CATALOG_URL` = `https://apps.mibcxb.org/current/index.json`
- Trigger `release` manually on `master` and confirm the signed installer,
  portable ZIP, checksums and GitHub Release are produced.

## Non-goals

- Purchasing or configuring a paid CA certificate or cloud signing service.
- Deploying packages to `apps.mibcxb.org/download/`.
