# Release Checklist

**Language:** [中文](../发布检查表.md) · [English](release-checklist.md)

For release steps and the rollback procedure, see the [Release Manual](release-manual.md).

## Server

- [ ] `server\.venv\Scripts\python -m pytest -q -m "not integration"` is all green.
- [ ] `server\.venv\Scripts\ruff check app tests ..\scripts` and `ruff format --check` pass.
- [ ] `ADMIN_TOKEN` is set to a strong random value, and `dev-token` / `change-me` are not used; an empty value is only used to explicitly disable the admin API.
- [ ] Postgres integration tests (CI `postgres` job) pass.
- [ ] `docker compose -f deploy/docker-compose.yml config` resolves successfully; the image builds successfully.
- [ ] Postgres is backed up; the private key is confirmed readable and not committed to the repository.
- [ ] After `POST /api/publish`, the signature of `current/index.json`, `stats`, and `generated_at` are checked.
- [ ] `GET /healthz` returns `database=ok`, `storage=ok`.
- [ ] `publish_runs` has records; the rollback path has been rehearsed.
- [ ] Evidence cleanup logs are normal; `EVIDENCE_DIR` has sufficient space.
- [ ] The `site_requests` migration has been applied; `SITE_REQUEST_RATE_LIMIT` / `QUARANTINE_*` are configured sensibly.
- [ ] Published direct entries missing a SHA-256 have been backfilled via `POST /api/apps/{key}/hash`.
- [ ] All entries with `signature_required=false` already have a SHA-256; sampled overrides match the catalog entries.
- [ ] The website submission → quarantine parsing → admin approve/reject flow has been rehearsed; after approval only a refresh is enqueued, never a direct publish.

## Client

- [ ] `cargo fmt --check`, `cargo clippy -- -D warnings`, and `cargo test` are all green.
- [ ] After running `server\.venv\Scripts\python scripts\make_e2e_fixture.py`, `cargo test --test e2e_local_test -- --ignored` passes.
- [ ] `npm run build` and `npm run tauri build` succeed; NSIS per-user installation is verified.
- [ ] The release build uses the production public key in `keys.prod.json`; the test public key in `keys.dev.json` is not included in the release package.
- [ ] `WINAPP_CATALOG_URL` is set to the real HTTPS catalog URL at build time.
- [ ] All items in [Acceptance Checklist](acceptance-checklist.md) are checked and recorded in [Acceptance Record](acceptance-record.md).
- [ ] The installer hash is recorded in the release notes.
- [ ] Proxy/API address validation on the settings page passes; an empty proxy means a direct connection, and an invalid proxy produces a clear message.
- [ ] Submitting an unrecognized app to the website succeeds; invalid URL/rate-limit messages are correct.
- [ ] An official CDN redirect with a SHA-256 can be downloaded and passes hash verification; out-of-scope redirects without a hash are still rejected.

## Catalog Quality

- [ ] Spot-check 10 apps: the official website domain is correct, download links are valid, and versions are not behind.
- [ ] Blacklist hits are 0; stale entries have a remediation plan.
- [ ] Spot-check that `download.size` / `download.sha256` match the actual files.
- [ ] Spot-check that `signer_subjects` (if configured) match the certificate subject.
