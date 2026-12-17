# Server Operations Manual

**Language:** [中文](../运维手册.md) · [English](operations-manual.md)

## 1. Initial Deployment

1. Generate signing keys on an offline machine:

   ```powershell
   server\.venv\Scripts\python scripts\gen_keys.py --out D:\secure\keys --key-id prod-2026-12
   ```

2. Generate the client production public key manifest `keys.prod.json` (public keys only; the file is ignored by `.gitignore`):

   ```powershell
   server\.venv\Scripts\python scripts\gen_client_keyring.py `
     --public-file D:\secure\keys\public.b64 --key-id prod-2026-12 `
     --out client\src-tauri\keys.prod.json
   ```

   - `keys.dev.json` is only for debugging and testing; release builds do not read it.
   - Release builds fail immediately if `keys.prod.json` is missing or still contains test public keys.
   - Release builds must set `WINAPP_CATALOG_URL` to a real HTTPS catalog URL.
   - After changing the production public key, you must re-run `npm run tauri build` and publish a new client version.
   - GitHub Actions release: set `secrets.CATALOG_KEYRING_JSON` to the contents of `keys.prod.json`, and `vars.CATALOG_URL` to the real HTTPS catalog URL.

3. Configure `deploy/.env` (see `deploy/.env.example`), setting at least:

   - `ADMIN_TOKEN` (required; use a strong random value; do not use `dev-token` / `change-me`. Compose rejects empty values)
   - `SIGNING_KEY_B64` / `SIGNING_KEY_ID`
   - `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`
   - `SEARCH_PROVIDER` / `SEARCH_API_KEY`
   - `COMPUTE_DOWNLOAD_HASH` / `DOWNLOAD_HASH_MAX_BYTES` (default `true` / 200MB)
   - `TRUST_DOWNLOAD_HASH` (default `true`; when a SHA-256 is present, allow official downloads to redirect to a public CDN)

4. Import seeds and overrides:

   ```powershell
   docker compose -f deploy/docker-compose.yml run --rm api python -c `
     "from pathlib import Path; from app.db import init_db, make_engine, session_factory; from app.seed_loader import load_seeds, apply_overrides; import os; e=make_engine(os.environ['DATABASE_URL']); init_db(e); s=session_factory(e)(); print(load_seeds(s, Path('seeds')), apply_overrides(s, Path('overrides')))"
   ```

5. Start the services and publish the first catalog version:

   ```powershell
   docker compose -f deploy/docker-compose.yml up -d
   curl -X POST -H "X-Admin-Token: <token>" http://localhost:8000/api/publish
   server\.venv\Scripts\python scripts\smoke_catalog.py http://localhost:8080/current
   ```

6. Check:

   ```powershell
   curl http://localhost:8000/healthz
   ```

   Expect `status=ok`, `database=ok`, and `storage=ok`.

## 2. Database Migrations

The project uses Alembic to manage the schema, with the baseline migration `20261119_0001`. The `init` service in `deploy/docker-compose.yml` automatically runs `alembic upgrade head`.

```powershell
# Run from the server directory
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\alembic revision --autogenerate -m "describe change"
```

- New database: run `upgrade head` directly.
- Existing database with manually created tables: the baseline uses `checkfirst` to create missing tables and does not delete existing data; if `alembic_version` does not exist, you can run `alembic stamp head` to mark the baseline.
- Back up the database before production changes, and validate the migration in staging.

## 3. Routine Inspections

- `GET /healthz`: database and static storage reachability.
- `GET /api/apps?status=stale`: stale entries.
- `GET /api/jobs?status=queued`: backlogged jobs; watch `error` and `attempts`.
- `GET /api/publish/runs`: recent publishes; if the catalog `generated_at` is more than 36h old, investigate.
- Evidence directory: under `EVIDENCE_DIR`, HTML/LLM/screenshots are stored per job; every 20 jobs, the worker purges records and files older than `EVIDENCE_RETENTION_DAYS` (default 30 days).
- Download hashing: G4 computes SHA-256 by streaming by default; when a file exceeds `DOWNLOAD_HASH_MAX_BYTES`, hashing is skipped while size and Authenticode verification are still retained.
- CDN redirects: when a catalog entry has a SHA-256, the client allows official links to redirect to a public HTTPS CDN, using the hash as the trust anchor; without a hash, every hop's domain must still match `allowed_hosts`. The server-side hash trust policy can be disabled with `TRUST_DOWNLOAD_HASH`.

## 4. Manual Corrections

### 3.1 Adopting the Official Site for an Unrecognized App

```bash
curl -X PUT -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"patch":{"official_site":"https://new.example/","allowed_hosts":["new.example"]},"note":"Adopt official site"}' \
  http://localhost:8000/api/apps/vendor/app/override
```

When `official_hosts` is empty, adopting a new domain is allowed; if `allowed_hosts` is not provided, the server automatically derives the registrable domain from the override URL. Afterwards you can trigger parsing with `POST /api/apps/vendor/app/refresh`, or set `status=landing` directly and publish.

### 3.2 Broken Direct Link

```bash
curl -X PUT -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"patch":{"download":{"type":"landing"},"status":"landing"},"note":"Official direct link broken"}' \
  http://localhost:8000/api/apps/vendor/app/override
curl -X POST -H "X-Admin-Token: $TOKEN" http://localhost:8000/api/publish
```

### 3.3 Pinning the Signer Subject

Catalog entries can specify trusted certificate organization names via the override's `match.signer_subjects`; the client verifies that the Authenticode subject contains one of them.

```json
{"patch":{"match":{"signer_subjects":["Vendor Inc."]}},"note":"Pin signer subject"}
```

### 3.4 Unsigned Official Installer

When an official installer is genuinely unsigned, you can mark an exemption in the override. The exemption only takes effect when the client's global signature switch is enabled, and the entry must have a SHA-256; without a hash, the client refuses direct-link downloads.

```bash
curl -X PUT -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"patch":{"download":{"signature_required":false}},"note":"Official installer is unsigned"}' \
  http://localhost:8000/api/apps/vendor/app/override
curl -X POST -H "X-Admin-Token: $TOKEN" http://localhost:8000/api/publish
```

Before publishing, confirm that the override returned by `GET /api/apps/vendor/app` has taken effect, and spot-check that `download.sha256` is non-empty in the catalog entry.

### 4.4 Reviewing User-Submitted Official Sites

The client can submit an official-site URL for an "unrecognized" app. The server only performs isolated parsing and does not add it to the catalog directly:

```bash
# View pending reviews
curl -H "X-Admin-Token: $TOKEN" "http://localhost:8000/api/site-requests?status=parsed"

# Approve: create/update the app and enqueue a regular refresh; fetching and gates still apply afterwards
curl -X POST -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"note":"Official site verified"}' \
  http://localhost:8000/api/site-requests/<request_id>/approve

# Reject
curl -X POST -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"note":"Impersonation site"}' \
  http://localhost:8000/api/site-requests/<request_id>/reject
```

- Public submission endpoint: `POST /api/site-requests`, rate-limited by client IP (`SITE_REQUEST_RATE_LIMIT`), with a cap on the total pending count (`SITE_REQUEST_MAX_PENDING`). If deployed behind a reverse proxy, you must trust only the proxy address, e.g. uvicorn `--proxy-headers --forwarded-allow-ips=<proxy-ip>`; do not use `*`, otherwise clients can spoof their source IP.
- Isolated fetching: static HTML only, no JS execution, no cookies/authentication, limited by `QUARANTINE_MAX_BYTES` / `QUARANTINE_TIMEOUT_S`, and only the registrable domain of the submitted URL and its subdomains are allowed.
- Parsing evidence is written to `EVIDENCE_DIR/quarantine`; nothing is written to AppRow or the catalog before approval.
- If background parsing fails, the status is `failed`; you can reject it and have the user resubmit.
- Playwright's robots.txt request is pinned to the verified IP; browser navigation and subresources still have a DNS rebinding time window, so at deployment you should restrict private-network access at the egress network, or use a proxy with pinned resolution.

### 4.5 Client Proxy and API Address

- The client settings page adds "Proxy address" and "API address".
- The proxy supports HTTP/HTTPS only; catalog fetching, downloads, and official-site submissions all go through the proxy; leave it blank for a direct connection.
- The API address is used for official-site submissions; non-local addresses must use HTTPS.
- Proxy credentials are stored locally in `settings.json`; remind users to protect that file.

### 4.6 Backfilling SHA-256

During routine inspection publishing, G4 streams each direct file once and writes `size` / `sha256`. For entries published before the upgrade, or written via seeds/manual direct links without a hash, you can trigger a backfill manually:

```bash
curl -X POST -H "X-Admin-Token: $TOKEN" \
  http://localhost:8000/api/apps/<vendor>/<product>/hash
```

- Enqueues a `hash_release` job; the worker downloads the file once, updates the latest published release, and then republishes the catalog.
- Subject to `DOWNLOAD_HASH_MAX_BYTES` (default 200MB); for larger installers, increase that value first.
- Returns 409 when there is no published release, the entry is not direct, or a SHA-256 already exists.
- The backfill makes the server actively access the official URL, and is still subject to URL/redirect/DNS safety validation.

## 5. Rollback

1. Use `GET /api/publish/runs` to find the target `catalog_version`.
2. Inspect `build/public/releases/<version>/` in local storage.
3. On Linux/Docker, `current` is a relative symlink to `releases/<version>`; point `current` back to the target version, or copy that version to `current`.
4. On a Windows development machine it is a directory copy; replace `current` directly.
5. Smoke test: `GET http://localhost:8080/current/index.json`, and confirm the signature and `generated_at`.

> Publishing automatically retains the 5 most recent versions; after a rollback, do not trigger the next publish immediately unless you have confirmed the new version is fixed.

## 6. Key Rotation

1. Generate a new key with `key_id = prod-2027-05`.
2. Keep both private keys on the server and continue publishing with the old key first.
3. After a client version embeds both public keys, switch `SIGNING_KEY_ID` to the new key and publish.
4. Keep the old key for at least two client release cycles; during that period, monitor client signature verification failures.

## 7. TLS and Backups

### TLS

- Static catalog: put the certificate at `deploy/certs/fullchain.pem` and `deploy/certs/privkey.pem`, then use:

  ```bash
  docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.tls.yml up -d
  ```

  This enables the 80→443 redirect and an HTTPS static catalog; `PUBLIC_BASE_URL` and the client `catalog_url` must use `https://`.
- API: do not expose port 8000 directly to the public internet; put an HTTPS reverse proxy or CDN in front, and set the client `api_url` to an HTTPS address.
- The certificate directory `deploy/certs/` is in `.gitignore`; do not commit private keys.

### Backups

```powershell
powershell -ExecutionPolicy Bypass -File scripts\backup_postgres.ps1 -OutDir D:\backups
```

- Recommended daily, and sync `D:\backups` to an offline/off-site location.
- Regularly rehearse restore: `psql` the backup into a temporary database and confirm that `apps`, `releases`, and `publish_runs` are readable.
- Private keys must be backed up separately offline; do not rely on database backups alone.

## 8. Troubleshooting

| Symptom | Investigation |
|---|---|
| Catalog not updated for 36h | scheduler liveness, `apps.next_run_at`, worker queue, `/healthz` |
| Many `gate G4` | official site redesign or hotlink protection; review evidence snapshots and LLM output, and manually override or downgrade to landing if necessary |
| Many `gate G6` | version flapping; check whether the page contains multiple version numbers, adjust the prompt, or pin the version manually |
| Client reports signature verification failure | `key_id` mismatch, clock skew, public key manifest not updated |
| Client reports signer subject mismatch | catalog `signer_subjects` inconsistent with the certificate subject; update the override or certificate |
| Download returns 403 | official hotlink protection; downgrade to landing, or manually specify a direct link if necessary |
| Evidence directory growth | check `EVIDENCE_RETENTION_DAYS` and the worker cleanup log `evidence.purged` |
| 404 after publishing | check the `current` link, whether `releases/<version>` is complete, and whether nginx follows symlinks |

## 9. Management Console (`/management/`)

The management console is a single-page app on the same domain as the catalog/API, at `https://apps.mibcxb.org/management/`. It uses a separate administrator password and an HttpOnly session, and does not put `ADMIN_TOKEN` in the browser; `ADMIN_TOKEN` remains for scripts/automation only. The public catalog and `/api` are unaffected by the management console switch.

### 9.1 Enabling and Environment Variables

Add the following variables to `deploy/.env` (real values are kept only on controlled machines and in `deploy/.env`; do not commit them to the repository or paste them into chats/tickets):

| Variable | Purpose | How to generate |
|---|---|---|
| `MANAGEMENT_UI_PASSWORD_HASH` | scrypt hash of the administrator password, format `scrypt$...` | Run `server\.venv\Scripts\python scripts\hash_management_password.py` from the repository root |
| `SESSION_SECRET` | signing key for the management console session cookie, a random value of at least 32 bytes | `openssl rand -hex 32` |
| `CONFIG_SECRET` | key used to encrypt LLM/Search secrets in `runtime_settings`, a random value of at least 32 bytes; must be identical for API and worker | `openssl rand -hex 32` |

Example `deploy/.env` entries (values must be wrapped in **single quotes**):

```ini
MANAGEMENT_UI_PASSWORD_HASH='scrypt$<n>$<r>$<p>$<salt_b64>$<hash_b64>'
SESSION_SECRET='<output of openssl rand -hex 32>'
CONFIG_SECRET='<output of openssl rand -hex 32>'
```

- **`MANAGEMENT_UI_PASSWORD_HASH` must be wrapped in single quotes.** Compose performs variable interpolation on `.env` values that are unquoted or double-quoted, replacing the fragments after each `$` in `scrypt$16384$8$1$...$...` with empty variables, which causes login to always fail. Single quotes prevent interpolation; do not manually remove the quotes after pasting, and it is also recommended to use single quotes for `SESSION_SECRET` / `CONFIG_SECRET`.
- The password hashing script prompts for the password twice (no echo in the terminal); it exits with a non-zero status if the input is empty, whitespace-only, or mismatched. The script prints only one line `scrypt$...`, never prints or writes the plaintext password, and can be pasted directly as `MANAGEMENT_UI_PASSWORD_HASH='scrypt$...'`.
- When `MANAGEMENT_UI_PASSWORD_HASH` or `SESSION_SECRET` is empty, management console login is disabled: `POST /management/api/login` returns 503 and login is impossible; the public catalog, client API, and `ADMIN_TOKEN` management endpoints are unaffected.
- Changing `MANAGEMENT_UI_PASSWORD_HASH` changes the administrator password; changing `SESSION_SECRET` invalidates existing sessions immediately and requires logging in again.
- **Back up `deploy/.env`, especially `CONFIG_SECRET`.** If `CONFIG_SECRET` is lost or changed, the encrypted LLM/Search secrets already stored in the database can no longer be decrypted, and the settings page shows a decryption failure; you must re-enter and save those secrets on the settings page (other runtime parameters are unaffected). Do not reuse `CONFIG_SECRET` as a signing private key.
- After changing environment variables, rebuild and restart the API/worker/scheduler (`CONFIG_SECRET` is shared by the API and worker):

  ```powershell
  docker compose --env-file deploy/.env -f deploy/docker-compose.yml build api worker scheduler
  docker compose --env-file deploy/.env -f deploy/docker-compose.yml up -d
  ```

- After startup, confirm that Compose has not swallowed the `$` characters in the hash (the command outputs only the number of `$` characters and does not reveal the hash content):

  ```powershell
  docker compose --env-file deploy/.env -f deploy/docker-compose.yml exec api python -c "import os; print(os.environ['MANAGEMENT_UI_PASSWORD_HASH'].count('$'))"
  ```

  The expected output is `5`; if it is `0` or less, check whether the single quotes were omitted, fix it, and restart the API.

### 9.2 1Panel Reverse Proxy

Add the following configuration to the `apps.mibcxb.org` site (consistent with design §11.3), then reload OpenResty:

```nginx
location = /management { return 301 /management/; }

location ^~ /management/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_http_version 1.1;
    add_header Cache-Control "no-store";
}

# The generic proxy for the public API prefix must not forward the management console API
location ^~ /winapp-api/management/ { return 404; }
```

- Do **not** add a trailing slash to `proxy_pass`; keep the `/management/` prefix; `/management/api/*` is served only by the API. The reverse proxy at the public entry must explicitly reject the management console prefix (see the `location ^~ /winapp-api/management/ { return 404; }` in §11), otherwise the generic proxy for `/winapp-api/` will forward to `/management/api/*`.
- `/management/` is not cached; `/current/` continues to use the existing static proxy.
- Optional: add an IP allowlist in the 1Panel site's "Access restrictions" or within that `location`, allowing only office/fixed egress IPs to access the management console:

  ```nginx
  # Example subnet (TEST-NET-1); replace with the actual egress IP
  allow 192.0.2.0/24;
  deny all;
  ```

- The reverse proxy must pass `X-Real-IP` / `X-Forwarded-For`; login rate limiting counts by client IP (5 failures per 5 minutes, locked for 5 minutes). In v1, rate-limit counters live in API process memory and support only a single API instance.

### 9.3 Runtime Configuration and Hot Reload

The settings page can modify LLM, Search, crawl/gate thresholds, rate limits, download hashing, evidence retention, public submission limits, and quarantine fetch limits. Configuration is stored in a single `runtime_settings` row in the database, where `llm_api_key` / `search_api_key` are encrypted with `CONFIG_SECRET`; the API returns only "configured/not configured" and the last 4 characters, never the plaintext.

- After saving, `version` increments by 1. The worker checks the version on each loop and rebuilds the LLM/Search/crawler/rate limiter when it changes; **new jobs use the new configuration immediately**, while running jobs finish with the old configuration.
- Public submission limits (`site_request_rate_limit`, `site_request_max_pending`) are read by the API and take effect after at most about 5 seconds of caching, with no restart required; quarantine fetch size/timeout also follow the new configuration.
- Infrastructure configuration such as signing keys, database address, storage root, `ADMIN_TOKEN`, management console password/session/encryption keys, and the evidence directory **cannot** be changed in the UI; you can only change `deploy/.env` and restart.
- When `CONFIG_SECRET` is not configured, you can still log in and save non-secret settings, but secret fields are read-only and saving returns 400; after configuring it, re-enter the LLM/Search secrets.

### 9.4 AI Site Analysis

1. **New analysis**: click "AI Analysis" on the app detail page, or enter any official-site URL on the "Analysis" page.
   - App target: uses the app's `official_site` / `download_page` and `official_hosts`, fetched by Playwright.
   - URL target: isolated static fetch, no JS execution, no cookies/authentication, size and timeout limits, and only the registrable domain of the submitted URL and its subdomains are allowed.
2. **Preview gates and evidence**: the job goes through `queued` → `running` → `parsed`; the detail page shows the version/download URL/confidence, the gate's `persist` / `publish` previews, and the per-job HTML/JSON/screenshot evidence.
3. **Adoption** (analysis results are never published automatically; administrator confirmation is required):
   - **Publish** (`publish`): when the gate allows publishing, write the release, mark it as published, and regenerate the catalog.
   - **Save only** (`save`): when the gate allows persistence, write an unpublished release for later manual handling.
   - **Manual verification** (`manual_verify`): the gate must allow persistence; after filling in a note, write and publish as a "confirmed match".
   - **Force** (`force`): available only when the gate allows persistence but rejects publishing, and a note is required; it **does not bypass `persist=false`**; when the gate fully rejects, you can only ignore it or improve the configuration and retry.
   - **Ignore** (`reject`): mark as `rejected` and do not write a release.
4. **Download host allowlist**: the registrable domain of the download URL must already be in the app's `official_hosts` / override `allowed_hosts`. The domain of the analyzed source page is added automatically; when the download domain is not in the allowlist, it is rejected by default, and you must explicitly check "Allow download host (allow_host)" when adopting; the server then writes that domain into the allowlist and records an audit entry. Force mode cannot skip this check either.
5. When a URL analysis has no corresponding app, you need to select an existing app before adopting, or create an app first (key, display name, official site).
6. "AI Analysis" is unavailable when no LLM is configured; when no Search is configured, only known official sites can be analyzed, and official sites cannot be discovered automatically.

### 9.4.1 DeepSeek Configuration (Available in Hong Kong)

DeepSeek's Chat and Search use the same API key:

| Field | Value |
|---|---|
| LLM Base URL | `https://api.deepseek.com` |
| LLM model | `deepseek-chat` |
| LLM API Key | Key created on the DeepSeek platform |
| Search Provider | `auto` |
| Search API Key | Brave Search API Key (fallback) |

In `auto` mode:

1. Search first using the official DeepSeek Search API (reusing the LLM API key).
2. When DeepSeek returns empty results or the request fails, automatically search the same query again with Brave.
3. When both fail, the query is treated as having no results.

DeepSeek Search endpoint:

```text
POST https://api.deepseek.com/v1/tools/search
```

Brave Search endpoint:

```text
GET https://api.search.brave.com/res/v1/web/search
```

Brave is an independent index, about `$5 / 1000 queries`, with a `$5` monthly credit and 50 QPS. DeepSeek is cheaper, Brave is more mature, and automatic fallback balances cost and stability.

Click "Test LLM connection" and "Test search connection" separately in the management console.

The Bing Search API was retired on 2025-08-11, and `bing` is no longer provided in the code. If an old configuration still uses `bing`, the server automatically migrates it to `auto` at startup.

### 9.5 Maintenance Page

- **Storage usage**: view the size and file count of `releases`, `current`, and the evidence directory.
- **Purge evidence**: purge by retention days, or clear all evidence; this deletes evidence records and files. Records that have not expired are never deleted by mistake.
- **Purge old versions**: keep the N most recent catalog versions (default 5, range 1–100); `current` is outside `releases/` and is never deleted.
- **Purge historical jobs**: delete `done` / `failed` jobs older than N days and their evidence; `queued` / `running` are never matched.
- **Purge audit logs**: delete records older than N days.
- All of the above operations are irreversible; the management console shows a second confirmation; results are written to the audit log (`actor=management`). Purging evidence/old versions does not affect the current `current` catalog.

### 9.6 Security Considerations

- The browser uses only a separate password + HttpOnly cookie (`winapp_management`, Path `/management`, valid for 12h, `SameSite=Lax`); all mutating requests carry a CSRF token.
- The cookie's `Secure` flag depends on the request scheme observed by the API: it is added only when the reverse proxy passes `X-Forwarded-Proto: https` and the API trusts that proxy (uvicorn `--forwarded-allow-ips`). The current configuration trusts only `127.0.0.1`; if 1Panel connects to the API through the Docker gateway, verify in the browser developer tools that the cookie actually carries `Secure` under HTTPS E2E; otherwise adjust the trusted proxy address.
- `ADMIN_TOKEN` is only for scripts/automation (`X-Admin-Token`); never put it in the frontend, URLs, logs, or screenshots.
- Login failures are rate-limited by IP; the reverse proxy must pass the real client IP, otherwise all requests are treated as coming from the same source.
- Optional: add an IP allowlist for `/management/` in 1Panel; this is a second layer of protection beyond the password.
- If the management console fails, first remove the 1Panel `/management/` reverse proxy to isolate it; the public catalog/API continue to work.

### 9.7 Post-Deployment Verification

```powershell
curl.exe -fsS https://apps.mibcxb.org/current/index.json | Select-Object -First 1
curl.exe -fsS https://apps.mibcxb.org/winapp-api/healthz
curl.exe -sS -o NUL -w "%{http_code}`n" https://apps.mibcxb.org/management/
curl.exe -sS -o NUL -w "%{http_code}`n" https://apps.mibcxb.org/management/api/session
```

Expected: catalog 200, `healthz` 200, management page 200 (HTML), unauthenticated `session` 401. Then confirm manually:

- You can log in, dashboard numbers are correct, and the app list/detail and override editing work.
- After configuring LLM/Search on the settings page, "Test connection/Test search" succeeds.
- Run an AI analysis for an app; after adopting and publishing, the catalog signature is valid.
- After purging evidence/old versions on the maintenance page, `current` is unaffected.
- Directly refreshing a deep link (e.g. `https://apps.mibcxb.org/management/apps/<key>`) returns the management page instead of 404.

## 10. Known Limitations

- When published content has not changed, re-signing is skipped; when there are changes, all shards are still re-signed (generated from the shards that actually exist); rewriting only changed shards is not yet implemented.
- Publish version numbers use second-level timestamps; two forced publishes within the same second require manual confirmation.
- The server does not extract the certificate subject from installers; `signer_subjects` is provided by seeds/overrides.

## 11. Current Deployment Instance (2026-12)

- Server: `<server-ip>`; 1Panel panel `<1panel-url>`.
- Deployment directory: `/opt/winapp-updater`; Compose file `deploy/docker-compose.yml`, environment file `deploy/.env`.
- Page sources: the site pages (`/`, `/WinappUpdater/`, `/download/`, `/donate/`, `/PikoViewer/`) live in the `apps.mibcxb.org` project; the `/apps/` list is generated by the server when the catalog is published. This repository's `scripts/deploy-download.ps1` only uploads the installer, portable ZIP and license/notice files to `build/public/download/`.
- Crawler protection: `robots.txt` and `openresty/crawler.conf` also live in the `apps.mibcxb.org` project.
- Container ports are bound to the local machine only: API `127.0.0.1:8000`, static catalog `127.0.0.1:8080`.
- Public entry (1Panel OpenResty, `apps.mibcxb.org` site):
  - Site homepage: `https://apps.mibcxb.org/`
  - Winapp Updater: `https://apps.mibcxb.org/WinappUpdater/`
  - Download: `https://apps.mibcxb.org/download/`
  - Cataloged apps: `https://apps.mibcxb.org/apps/`
  - Support: `https://apps.mibcxb.org/donate/`
  - Catalog: `https://apps.mibcxb.org/current/index.json`
  - API: `https://apps.mibcxb.org/winapp-api`
- Site reverse proxy:
  - `/` → `http://127.0.0.1:8080`
  - `/winapp-api/` → `http://127.0.0.1:8000/` (`location ^~ /winapp-api/` with a trailing slash on `proxy_pass` to strip the prefix; `/winapp-api` 301 to `/winapp-api/`)
  - `/winapp-api/management/` → 404 (`location ^~ /winapp-api/management/ { return 404; }`, taking precedence over the generic prefix above). The management console API is reachable only through the `/management/` reverse proxy.
- DNS: `apps.mibcxb.org` CNAME → `mibcxb.org` (A `<server-ip>`).
- Certificate: Let's Encrypt `apps.mibcxb.org`, auto-renewed; the site listens only on 443, and HTTP is 301-redirected to HTTPS by the default site.
- Signing: `SIGNING_KEY_ID=prod-2026-12`; the client embeds `client/src-tauri/keys.prod.json`.
- Client build:

  ```powershell
  $env:WINAPP_CATALOG_URL = "https://apps.mibcxb.org/current/index.json"
  cd client
  npm run tauri build
  ```

- Note: if the site configuration for `nexus.mibcxb.org` contains `listen 80 ssl`, it will pollute port 80 and cause other sites to return SSL 400; make sure it uses only `listen 443 ssl`.

## 12. Keyword Research and Client Browsing (2026-12)

- The client's "Browse" page searches only the loaded signed catalog and does not call AI; when there is no match it shows "Not indexed".
- "Submit search keywords" in settings is **off by default**; when enabled, the client silently reports `POST /api/search-keywords` only when the user actively searches on the Browse page; when disabled, it never calls the reporting endpoint. When there is no match and the switch is off, the page shows a "Go to settings" entry.
- The server deduplicates and accumulates by normalized keyword in `keyword_searches`; the reporting endpoint is rate-limited by real client IP (`KEYWORD_REPORT_RATE_LIMIT` / `KEYWORD_REPORT_DAILY_LIMIT`) and does not call AI. Keywords are retained for `KEYWORD_RETENTION_DAYS` (default 180 days), and a nightly job purges expired keywords; research results are retained for review.
- Nightly job: every day at `KEYWORD_RESEARCH_HOUR` (default 3, Asia/Shanghai), the scheduler enqueues `keyword_research`. The job first merges/denoises with the LLM, then searches with the configured Search Provider (recommended: `deepseek`) and verifies with the LLM; per night at most `KEYWORD_RESEARCH_MAX_KEYWORDS` (default 50), at most `KEYWORD_RESEARCH_QUERIES_PER_KEYWORD` (default 2) per keyword, and the same keyword cools down for `KEYWORD_RESEARCH_COOLDOWN_DAYS` (default 30).
- Results are written to `keyword_research`; only results with a candidate official site enter `pending_review`. The "Keyword Research" page in the management console lets you adopt/ignore; adoption reuses the site-request/app creation and refresh flow and still goes through the existing gates.
- Prerequisites: configure LLM/Search and test the connection in the management console "Settings"; when not configured, the job is marked `skipped`.
- Migration: `20261204_0003 → 20261207_0004`; rebuild api/worker/scheduler; rebuild the client.
- Manual verification: search for an already-indexed app in the client; search for a non-existent term and confirm "Not indexed"; turn the switch on, search again, and check the `keyword_searches` count; after waiting for/manually triggering the nightly job, `pending_review` appears in the management console "Keyword Research"; after adoption, the app becomes indexed.
