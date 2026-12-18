# Release Manual

**Language:** [中文](../发布手册.md) · [English](release-manual.md)

Applies to: server, signed catalog, and Windows client. On release day, follow this document from top to bottom.

Related documents:

- [Release Checklist](release-checklist.md): tick off each item
- [Operations Manual](operations-manual.md): deployment, keys, TLS, backups, troubleshooting
- [Acceptance Checklist](acceptance-checklist.md): manual Windows acceptance
- [Acceptance Record](acceptance-record.md): record acceptance results
- [Code Signing](code-signing.md): Authenticode signing and PFX application process

> Principle: **publish the server and catalog first, the client last**. Once a client is released it cannot be recalled, so you must first confirm the catalog is downloadable and its signature verifiable.

---

## 0. One-time Setup

### 0.1 Production Signing Keys

Private keys live only on offline/controlled machines and never enter the repository; the client only embeds public keys.

```powershell
server\.venv\Scripts\python scripts\gen_keys.py `
  --out D:\secure\keys --key-id prod-2026-12

server\.venv\Scripts\python scripts\gen_client_keyring.py `
  --public-file D:\secure\keys\public.b64 --key-id prod-2026-12 `
  --out client\src-tauri\keys.prod.json
```

- `client\src-tauri\keys.prod.json` is ignored by `.gitignore` and must not be committed.
- Private key file: `D:\secure\keys\private.b64`, backed up offline.
- Server settings:
  - `SIGNING_KEY_B64` = private key contents
  - `SIGNING_KEY_ID` = `prod-2026-12`
- GitHub Actions:
  - `secrets.CATALOG_KEYRING_JSON` = full contents of `keys.prod.json`
  - `vars.CATALOG_URL` = real HTTPS catalog address
- A release build fails immediately if the production key is missing, a test key is present, or the catalog address is not HTTPS. This is expected behavior.

### 0.2 Administrator Token

```powershell
openssl rand -hex 32
```

Write the result into `ADMIN_TOKEN` in `deploy\.env`.

- Never use `dev-token`, `change-me`, or an empty value in production.
- An empty value disables all admin endpoints; the server also rejects `dev-token` at startup.
- Compose fails immediately when `ADMIN_TOKEN` is not set.

### 0.3 TLS

- Put the certificate at `deploy\certs\fullchain.pem` and `deploy\certs\privkey.pem`.
- Use the TLS override for the static catalog:

```powershell
docker compose -f deploy\docker-compose.yml `
  -f deploy\docker-compose.tls.yml up -d --build
```

- In production, `PUBLIC_BASE_URL`, the client `catalog_url`, and the client `api_url` must all be `https://`.
- Do not expose port 8000 of the API directly to the public internet; put it behind an HTTPS reverse proxy or CDN.

### 0.4 Tools and Environment

- Node.js 22, Rust stable, Python 3.12.
- Docker + Docker Compose (server release and Postgres verification).
- A clean Win10/Win11 x64 virtual machine (client acceptance).
- Network/proxy access to official download sources.

---

## 1. Before Release: Versions and Changes

1. Confirm `git status` is clean.
2. Update version numbers:
   - `client/src-tauri/tauri.conf.json` → `version`
   - `client/package.json` → `version`
   - `server/pyproject.toml` → `version`, if needed
3. Update the release notes: new features, fixes, known issues, installer SHA-256.
4. Confirm the catalog seed/override has no unreviewed manual changes.

---

## 2. Full Local Verification

### 2.1 Client

```powershell
cd client
npm ci
npm run check
npm run build

cd src-tauri
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test
```

Client e2e:

```powershell
cd ..\..   # back to the repository root
server\.venv\Scripts\python scripts\make_e2e_fixture.py
cd client\src-tauri
cargo test --test e2e_local_test -- --ignored
```

### 2.2 Server

```powershell
cd server
.venv\Scripts\python -m pytest -q -m "not integration"
.venv\Scripts\python -m ruff check app tests ..\scripts
.venv\Scripts\python -m ruff format --check app tests ..\scripts
```

### 2.3 Docker / Postgres

```powershell
docker compose -f deploy\docker-compose.yml config
docker build -f server\Dockerfile -t winapp-updater-server:local .
```

CI runs the Postgres jobs integration tests and API smoke tests; it is also recommended to run them locally when Docker is available.

### 2.4 Windows Acceptance

On a clean VM, execute the [Acceptance Checklist](acceptance-checklist.md), focusing on:

- First scan, catalog loading, cache/offline.
- Download progress/cancel, SHA-256, Authenticode.
- UAC installation, re-scan after installation.
- Registry uninstall, portable Recycle Bin uninstall, cancelling UAC.
- Proxy, API address, official website submission, CDN redirect.
- NSIS per-user install/uninstall.

Write the results into the [Acceptance Record](acceptance-record.md).

**If it does not pass, do not release the client.**

---

## 3. Server Release

### 3.1 Backup

```powershell
powershell -ExecutionPolicy Bypass -File scripts\backup_postgres.ps1 -OutDir D:\backups
```

Sync the backup to a different machine/offline location. Confirm the private key is not in the database backup.

### 3.2 Configure `deploy\.env`

At minimum, confirm:

```ini
ADMIN_TOKEN=<strong random value>
POSTGRES_USER=app
POSTGRES_PASSWORD=<strong random value>
POSTGRES_DB=app
SIGNING_KEY_B64=<production private key>
SIGNING_KEY_ID=prod-2026-12
PUBLIC_BASE_URL=https://your-domain/current
```

For everything else, check LLM, search, hashing, rate limiting, and the evidence directory per the [Operations Manual](operations-manual.md).

### 3.3 Build and Start

```powershell
docker compose -f deploy\docker-compose.yml config
docker compose -f deploy\docker-compose.yml up -d --build
```

When TLS is enabled:

```powershell
docker compose -f deploy\docker-compose.yml `
  -f deploy\docker-compose.tls.yml up -d --build
```

The `init` service runs the Alembic migrations. Confirm the migration succeeded before continuing.

### 3.4 Health Check

```powershell
Invoke-RestMethod https://your-domain/healthz
```

Expected:

```json
{"status":"ok","database":"ok","storage":"ok"}
```

Also check the API admin surface:

```powershell
$env:ADMIN_TOKEN = "<strong random value>"
$h = @{ "X-Admin-Token" = $env:ADMIN_TOKEN }
Invoke-RestMethod -Headers $h https://your-domain/api/apps?limit=5
```

### 3.5 Publish Catalog

```powershell
$h = @{ "X-Admin-Token" = $env:ADMIN_TOKEN }
Invoke-RestMethod -Method Post -Headers $h https://your-domain/api/publish
```

Check:

- `GET /api/publish/runs` contains this run.
- `generated_at` and `stats.apps` in `current/index.json` look correct.
- `signature.key_id` equals `prod-2026-12`.
- Verify the signature with the production public key (do not use the test key from `smoke_catalog.py`):

```powershell
$env:PUBLIC_KEY_B64 = Get-Content D:\secure\keys\public.b64 -Raw
$env:PYTHONPATH = "server"
server\.venv\Scripts\python -c "import base64,json,os,urllib.request; from nacl.signing import VerifyKey; from app.sign import verify_document; doc=json.load(urllib.request.urlopen('https://your-domain/current/index.json')); key=VerifyKey(base64.b64decode(os.environ['PUBLIC_KEY_B64'])); print(verify_document(doc,key,{'prod-2026-12'}))"
```

Expected output is `True`.

### 3.6 Backfill Missing Hashes

For published direct entries that are missing a SHA-256:

```powershell
Invoke-RestMethod -Method Post -Headers $h `
  https://your-domain/api/apps/<vendor>/<product>/hash
```

Confirm the task completed, the catalog was republished, and the entry now has `download.sha256`.

### 3.7 Website Submission Review Drill

1. Submit a test official website.
2. Confirm it enters isolated parsing.
3. Approve/reject as an administrator.
4. Confirm that approval only enqueues `refresh_app` and does not publish directly.
5. Clean up the test data.

### 3.8 Management Console Deployment and Verification

The management console is available at `https://apps.mibcxb.org/management/`; for full details see [Operations Manual Section 9](operations-manual.md#9-management-console-management).

1. Write the management console variables into `deploy/.env` (real values must not be committed to the repository or written into release notes):
   - `MANAGEMENT_UI_PASSWORD_HASH`: run `server\.venv\Scripts\python scripts\hash_management_password.py` from the repository root, paste only the hash it outputs, and write it in single-quoted form: `MANAGEMENT_UI_PASSWORD_HASH='scrypt$...'`. Compose interpolates `$...` in unquoted or double-quoted values, which causes login failures.
   - `SESSION_SECRET`, `CONFIG_SECRET`: run `openssl rand -hex 32` for each, and likewise wrap them in single quotes.
2. Rebuild and restart the API/worker/scheduler:

   ```powershell
   docker compose --env-file deploy/.env -f deploy/docker-compose.yml build api worker scheduler
   docker compose --env-file deploy/.env -f deploy/docker-compose.yml up -d
   ```

   After startup, follow [Operations Manual §9.1](operations-manual.md#91-enabling-and-environment-variables) to confirm that `MANAGEMENT_UI_PASSWORD_HASH` still contains 5 `$` characters (expected output `5`).

3. On the 1Panel `apps.mibcxb.org` site, add the `/management/` reverse proxy as described in [Operations Manual §9.2](operations-manual.md#92-1panel-reverse-proxy), then reload OpenResty.
4. Verify (expected: catalog 200, `healthz` 200, management page 200, unauthenticated `session` 401):

   ```powershell
   curl.exe -fsS https://apps.mibcxb.org/current/index.json | Select-Object -First 1
   curl.exe -fsS https://apps.mibcxb.org/winapp-api/healthz
   curl.exe -sS -o NUL -w "%{http_code}`n" https://apps.mibcxb.org/management/
   curl.exe -sS -o NUL -w "%{http_code}`n" https://apps.mibcxb.org/management/api/session
   ```

5. After signing in, check the dashboard, configure LLM/Search and test the connection, run AI analysis on an app and publish it, and confirm the catalog signature; after cleaning up evidence/old versions, confirm `current` is unaffected.

---

## 4. Client Release

### 4.1 Confirm the Production Keyring

```powershell
Test-Path client\src-tauri\keys.prod.json
```

It must exist and must not be a test key. The file contents look like:

```json
[
  {
    "key_id": "prod-2026-12",
    "public_key_b64": "..."
  }
]
```

### 4.2 Build

```powershell
$env:WINAPP_CATALOG_URL = "https://your-domain/current/index.json"
cd client
npm ci
npm run tauri build
```

Artifacts:

```text
client\src-tauri\target\release\bundle\nsis\*.exe
```

Record the installer SHA-256:

```powershell
Get-FileHash client\src-tauri\target\release\bundle\nsis\*.exe -Algorithm SHA256
```

### 4.3 Installer Acceptance

On a clean VM, confirm once more:

- Per-user installation requires no administrator rights.
- The production catalog loads on first launch after installation.
- Settings are saved and still apply after restart.
- Proxy/API address validation.
- Submitting an official website for an unrecognized app.
- The browse page can search the catalog; when an app is not included, it shows "not included".
- "Submit search keyword" is off by default; when off, searches are not reported; when on, they are reported silently.
- The "Keyword Research" pending-review page in the management console can adopt/ignore items.
- The policy for unsigned official packages such as 7-Zip behaves as expected.
- The uninstall entry works; the portable version's directory/shortcut goes to the Recycle Bin.

### 4.4 Tag and Publish

```powershell
git tag v1.0.0
git push origin v1.0.0
```

The release workflow will:

1. Run the client's `npm run check`, `cargo fmt/clippy/test`.
2. Write `keys.prod.json` from `secrets.CATALOG_KEYRING_JSON`.
3. Import the signing certificate from `secrets.WINDOWS_CERT_PFX_BASE64` / `WINDOWS_CERT_PASSWORD`; it fails immediately if the certificate is missing.
4. Use `vars.CATALOG_URL` to call `build-signed.ps1` to build the signed installer and the portable ZIP.
5. Call `verify-signatures.ps1` to enforce verification of the certificate, timestamp, and signature status.
6. Generate `SHA256SUMS.txt` and attach the installer, ZIP, and checksums to the GitHub Release.
7. Run the server's `pytest` and `ruff`, then build and push the API image `ghcr.io/<owner>/winapp-updater-server:v1.0.0` and the worker image `ghcr.io/<owner>/winapp-updater-server:v1.0.0-worker`.

Confirm:

- GitHub Actions is all green.
- The Release contains the installer, the portable ZIP, and `SHA256SUMS.txt`.
- The installer and the EXE inside the ZIP are both `Valid` and timestamped.
- The API image's start command is `uvicorn`, not the worker.

### 4.5 Deploy Download Files and Pages

Download files are uploaded by this repository's script; pages are maintained in the `apps.mibcxb.org` project:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy-download.ps1 `
  -SetupPath client\src-tauri\target\release\bundle\nsis\winapp-updater_1.0.0_x64-setup.exe `
  -PortablePath client\src-tauri\target\release\bundle\portable\winapp-updater_1.0.0_x64-portable.zip
```

The script uploads only the installer, portable ZIP, `THIRD-PARTY-NOTICES.txt`, `LICENSE-*`, `NOTICE` and `LICENSES/`; it never overwrites `index.html`. It prints the new byte sizes and SHA-256 values; copy those into `download/index.html` in the `apps.mibcxb.org` project.

Current live page paths:

- Site homepage: `https://apps.mibcxb.org/`
- Winapp Updater: `https://apps.mibcxb.org/WinappUpdater/`
- Download: `https://apps.mibcxb.org/download/`
- Cataloged apps: `https://apps.mibcxb.org/apps/`
- Support: `https://apps.mibcxb.org/donate/`

---

## 5. 24 Hours After Release

- `GET /healthz` consistently reports `database=ok`, `storage=ok`.
- `GET /api/publish/runs` shows no abnormal failures.
- `site_requests` is not piling up; rate limiting and isolated parsing work normally.
- `jobs` has no large backlog of `failed` / `queued`.
- Catalog `generated_at` is no more than 36h old.
- Evidence directory, disk, and log space are normal.
- Client signature verification failures / catalog validation failures have not increased abnormally.
- Backup tasks ran successfully.

---

## 6. Rollback

### 6.1 Catalog Rollback

1. Use `GET /api/publish/runs` to find the previous `catalog_version`.
2. Find the target version under `build/public/releases/<version>/`.
3. Linux/Docker: point `current` back to that version.
4. Windows: copy that version over `current`.
5. Re-verify the signature and check `generated_at`.

After rolling back, do not publish again immediately unless you have confirmed the issue is fixed.

### 6.2 Server Rollback

- Redeploy the previous image tag.
- Database migrations only move forward by default; to downgrade, back up first and confirm the migration's `downgrade` is available.
- After rolling back, re-run `/healthz` and the catalog signature verification.

### 6.3 Client Rollback

The client has no automatic update channel. Release a fixed version and mark the affected versions in the release notes.

### 6.4 Key Rotation

1. Generate a new key and update the server's `SIGNING_KEY_ID`.
2. New clients embed both the old and new public keys.
3. Remove the old key after observing two client release cycles.
4. If a private key is leaked, rotate immediately and assess whether published catalogs need to be re-signed.

---

## 7. Common Failures

| Symptom | Cause | Action |
|---|---|---|
| Build reports `release build requires keys.prod.json` | Missing production public key | Generate/inject `keys.prod.json` |
| Build reports `must not use the development catalog key` | Test key used by mistake | Switch to the production key |
| Build reports `WINAPP_CATALOG_URL` | Not set or not HTTPS | Set the real HTTPS catalog address |
| compose reports `ADMIN_TOKEN must be set` | Admin token not configured | Write it into `deploy/.env` |
| Admin API returns 401 | Token wrong/empty | Check `ADMIN_TOKEN` |
| Management console login 503 | `MANAGEMENT_UI_PASSWORD_HASH` / `SESSION_SECRET` empty | Configure per [Operations Manual §9.1](operations-manual.md#91-enabling-and-environment-variables), then restart the API |
| Management console password is always wrong | `MANAGEMENT_UI_PASSWORD_HASH` not single-quoted, so Compose interpolates `$...` to empty | Wrap the hash in single quotes, restart the API, and confirm the `$` count is 5 per the Operations Manual |
| Settings page shows key decryption failed | `CONFIG_SECRET` lost or changed | Restore the original value, or re-enter the LLM/Search keys |
| Client reports signature verification failure | Catalog key does not match the client keyring | Check `key_id` and `keys.prod.json` |
| 7-Zip cannot be installed | Installer unsigned and catalog not exempted | Mark the catalog entry `signature_required=false`, and it must have a SHA-256 |
| Install/uninstall fails but the UI shows success | Old version does not propagate exit codes | Upgrade to a version with `-PassThru`; check the installer exit code |
| Portable uninstall is blocked | Shared directory/system directory/path junction | Handle manually; do not force delete |
| Catalog 404 | `current` pointer/mount error | Check `build/public/current` and the nginx mount |
| Evidence directory growth | Retention days/cleanup task abnormal | Check `EVIDENCE_RETENTION_DAYS` and worker logs |

---

## 8. Release Gates

Release is allowed only when all of the following conditions are met:

- [ ] Server tests, Ruff, Docker build, and Postgres CI pass.
- [ ] Server `ADMIN_TOKEN` is a strong random value and not a default.
- [ ] Management console `MANAGEMENT_UI_PASSWORD_HASH` / `SESSION_SECRET` / `CONFIG_SECRET` are configured, and `/management/` login and verification pass.
- [ ] Production keyring is injected and the test key is not in the release package.
- [ ] `WINAPP_CATALOG_URL` is a real HTTPS address.
- [ ] TLS is enabled, and the API is not exposed directly.
- [ ] Postgres is backed up, and the private key has an offline backup.
- [ ] The catalog is published and passes signature verification with the production public key.
- [ ] The Windows acceptance checklist fully passes and is recorded.
- [ ] Client browse page search, the not-included notice, and the keyword reporting toggle are verified.
- [ ] Nightly keyword research and the "Keyword Research" pending-review page are verified on staging.
- [ ] The installer SHA-256 is written into the release notes.
- [ ] The rollback path is confirmed.
