# Client Acceptance Record

**Language:** [中文](../验收记录.md) · [English](acceptance-record.md)

> Status: Local automated acceptance, P0/P1/P2 security-hardening verification, the 2026-12-30 signed 1.0.0 rebuild, artifact upload, Release v1.0.0 asset update and online cross-check are completed. The clean-VM manual UI acceptance in `acceptance-checklist.md` and a real GitHub Actions `release.yml` release run remain pending. Manual rows below stay "Pending" and are not replaced by automated tests.

| Item | Content |
|---|---|
| Date | 2026-12-30 |
| Client version | 1.0.0 (`client/package.json`, `client/src-tauri/Cargo.toml`, `client/src-tauri/tauri.conf.json`; server/management also 1.0.0) |
| Catalog version | Local signed fixture `2026-11-18T08:10:35Z` (e2e/catalog tests); production catalog not fetched during local acceptance |
| System | Current development machine Windows 11 x64 with PowerShell 5.1, Python 3.12, Node.js 22, Rust stable; clean Win10 1809+ / Win11 x64 VM pending |
| Tester | winapp-updater dev (local automated verification); manual UI acceptance pending |

## Results

### Manual acceptance checklist (pending)

| Acceptance item | Result | Notes |
|---|---|---|
| Scan: registry applications | Pending | Requires manual run on a clean Win10/Win11 VM |
| Scan: portable build | Pending | Requires manual run on a clean Win10/Win11 VM |
| False positives on system components | Pending | Count pending manual check |
| Offline use of cache | Pending | Cache-time banner needs manual confirmation |
| Tampered config rejected | Pending | Automated unit tests cover rejection; UI prompt needs manual confirmation |
| Hash/signature failure rejection | Pending | Automated unit tests cover deletion/rejection; manual installer flow pending |
| Signer subject verification | Pending | P0 exact-field matching covered by unit tests; real certificate flow pending |
| UAC cancellation | Pending | Requires manual UI confirmation |
| Rescan after installation | Pending | Requires manual UI confirmation |
| Skip version | Pending | Requires manual UI confirmation |
| Concurrent downloads and cancellation | Pending | Requires manual UI confirmation |
| Old installer cleanup | Pending | Requires manual confirmation |
| per-user install/uninstall | Pending | Requires manual confirmation |
| Prompt on old systems without WebView2 | Pending | Requires old-system VM confirmation |

### Local automated evidence (rerun on 2026-12-30)

| Check | Command | Result |
|---|---|---|
| Client formatting | `cargo fmt --check --manifest-path src-tauri/Cargo.toml` | Passed |
| Client lints | `cargo clippy --manifest-path src-tauri/Cargo.toml -- -D warnings` | Passed, 0 warnings |
| Client tests | `cargo test --manifest-path src-tauri/Cargo.toml` | Passed: 54 unit passed / 1 ignored (network integration); catalog_test 11, download_registry_test 3, download_test 10, matcher_test 15, net_test 4, orchestrate_test 9, registry_test 8, shortcuts_test 10, state_test 3, uninstall_test 8, verify_install_test 11, version_test 3 all passed |
| Client e2e | `server/.venv/Scripts/python scripts/make_e2e_fixture.py` then `cargo test --manifest-path src-tauri/Cargo.toml --test e2e_local_test -- --ignored` | 1 passed |
| Frontend check | `npm run check` (client/) | `svelte-check found 0 errors and 0 warnings` |
| Server lint | `ruff check app tests ../scripts`, `ruff format --check app tests ../scripts` (server/) | Passed, 93 files formatted |
| Server unit tests | `pytest -q -m "not integration"` (server/) | 625 passed, 3 deselected (after P2 and follow-up patch added 3 tests; `tests/test_release_consistency.py` 8 passed) |
| Release consistency tests | `pytest -q tests/test_release_consistency.py` | 8 passed (consistent, hash mismatch, missing/extra assets, tag/version mismatch, --tag with missing release tag_name, required assets, missing/malformed site metadata, local CLI fixture) |
| Deploy script syntax | PowerShell 5.1 `Parser::ParseFile` on `scripts/deploy-download.ps1` | Passed (Syntax OK) |
| Deploy script dry run | `powershell -ExecutionPolicy Bypass -File scripts/deploy-download.ps1 -DryRun -AllowSelfSigned` | Passed, exit 0; signature check passed and printed SHA256SUMS/upload plan; no SSH, upload or site file change |
| Deploy script temp site | Copied required apps.mibcxb.org files to a temp dir and ran `deploy-download.ps1 -UpdateSiteOnly -SiteRepo <temp> -AllowSelfSigned` | Passed, exit 0; temp `release.json` gained `setupName`/`portableName`, rendered page contains expected filenames and SHA-256; real apps.mibcxb.org repo untouched |
| Deploy script missing site failure | `deploy-download.ps1 -DryRun -AllowSelfSigned -SiteRepo <invalid path>` | Failed as expected, exit 1 (site repo not found) |
| Workflow YAML | PyYAML `safe_load` on all 5 `.github/workflows/*.yml` | All passed |
| Pinned actions | Regex over all `uses:` | All pinned to 40-char commit SHAs; `verify-release.yml` run script does not interpolate `inputs.*` directly |
| Version check | Read client/server/management version fields | All remain `1.0.0` |

### Security hardening and automated coverage (P0/P1/P2)

| Hardening item | Implementation | Automated coverage | Status |
|---|---|---|---|
| Exact signer subject matching; bare expectations only match `O`; reject substring/multi-field spoofing/case mismatch/malformed input | `client/src-tauri/src/verify.rs` | `verify.rs` unit tests and `verify_install_test.rs` (including `CN=Evil, O=Evil, OU=mibcxb` rejection) | Passed |
| CI pinned publisher thumbprint `3731ECF94DFD8EEC367B484BC4F75E38855830B9` | `.github/workflows/release.yml` | YAML parse and static logic check; real workflow pending | Code ready |
| Least-privilege workflows, `persist-credentials: false`, SHA-pinned actions, `workflow_dispatch` master-only, pre-release e2e/Postgres/Playwright/worker-smoke gates | `.github/workflows/*.yml` | YAML parse and uses regex; real CI run pending | Code ready |
| Post-release Release/SHA256SUMS/download-page consistency verification (including tag version, required assets and missing release tag_name when expected tag is supplied) | `scripts/verify_release_consistency.py`, `.github/workflows/verify-release.yml` | `tests/test_release_consistency.py` 8 passed; local CLI fixture success/failure; workflow inputs passed via env | Passed (local) |
| Deploy script mandatory signature verification (both setup and portable.zip actually verified via in-process array call), SHA256SUMS generation/upload, release.json/download-page sync, transactional backup/rollback, staging outside webroot (custom `-RemoteTempDir` inside webroot rejected), missing site repo fails by default | `scripts/deploy-download.ps1` | PowerShell syntax, `-DryRun`, positive two-artifact verification, unsigned-portable temp-copy negative case exit 1, temp-site `-UpdateSiteOnly`, missing-site exit 1, webroot/`..` temp dirs exit 1; real 2026-12-30 `-SkipSiteUpdate` upload succeeded | Passed |
| `catalog_url` HTTPS enforcement (loopback HTTP exception only), reject userinfo/query/fragment/non-index.json | `client/src-tauri/src/net.rs`, `commands.rs`, `catalog/mod.rs` | `net_test.rs`, `commands.rs` unit tests, `fetch_catalog` rejection test | Passed |
| Persistent per-URL rollback anchor outside cache, updated after verification, fail-closed on corruption, in-process synchronization, single `/index.json` suffix strip | `client/src-tauri/src/catalog/mod.rs` | `catalog_test.rs` (first run, equal/newer, old rejected after cache clear, URL isolation, corrupt anchor fail-closed) and unit tests (concurrent updates/downgrade rejection/identity suffix) | Passed |
| New `SECURITY.md` security policy | `SECURITY.md` | Document review | Completed |

### Release close-out and online verification (2026-12-30 follow-up)

- Signed 1.0.0 rebuild on Windows (publisher certificate thumbprint `3731ECF94DFD8EEC367B484BC4F75E38855830B9`): setup `3076520` / `d3d7ab82…a502`, portable.zip `3913659` / `3c5b99e8…8e68`, THIRD-PARTY-NOTICES.txt `224551` / `a11dc73d…c289`; `verify-signatures.ps1` passed for both artifacts and the EXE inside the ZIP (`-AllowSelfSigned` only relaxes the untrusted self-signed root).
- Upload and site sync: `scripts/deploy-download.ps1 -SkipSiteUpdate -AllowSelfSigned` uploaded only artifacts/licenses/notices/SHA256SUMS.txt (SHA256SUMS 295B / `f2869931…3cc`); after apps.mibcxb.org site sync, online `release.json` (382B) and `WinappUpdater/` page (24772B) were updated.
- Public online cross-check passed: downloaded setup/portable/notices bytes and SHA-256 match, `sha256sum -c SHA256SUMS.txt` OK for all three entries; `release.json` fields (version/setupName/portableName/size/portableSize/buildDate/hashes) match; page wording is accurate self-signed `mibcxb.org` + SmartScreen/unknown-publisher warning with no old misleading unsigned wording; downloaded EXE and ZIP inner EXE signatures/timestamps/DigiCert chain verified (Status=UnknownError only due to untrusted self-signed root).
- GitHub Release v1.0.0 (id 487555945) assets were updated on 2026-12-30 to the new build: `SHA256SUMS.txt` 295B / `f2869931…3cc`, `THIRD-PARTY-NOTICES.txt` 224551B / `a11dc73d…c289`, portable 3913659B / `3c5b99e8…8e68`, setup 3076520B / `d3d7ab82…a502`, with no old assets remaining; Release body remains the existing Full Changelog (no stale hash notes). `verify_release_consistency.py --tag v1.0.0`: RESULT PASS (37/37); `verify-release.yml` workflow_dispatch (run 52680225570) succeeded.
- Backup directory `/opt/winapp-updater/build/.winapp-backup-before-1.0.0-rebuild-20261230T041807Z` was removed after confirming online hashes matched expectations; download directory and site file hashes were unchanged after cleanup.

### Not executed / pending

- Real GitHub Actions `release.yml` run (PFX import, pinned thumbprint assertion, client e2e, Postgres/Playwright integration, image build/push, Release creation) was still not triggered; this round used a local signed build plus manual update of the existing Release v1.0.0 assets, without moving/creating tags or creating a new Release.
- `verify-release.yml` was manually triggered on 2026-12-30 and succeeded (see above); the earlier local FAIL under old assets was resolved by the Release asset update.
- CI Postgres migration/integration and Playwright crawler integration passed in regular GitHub Actions CI; locally only default `pytest -m "not integration"` ran (625 passed / 3 deselected), and local Postgres/Playwright services were not started separately.
- Real SSH/scp upload was executed (artifacts/licenses/notices/SHA256SUMS.txt only, no site files touched); site pages and release.json were deployed by the apps.mibcxb.org team and passed public online cross-check.
- Manual UI acceptance on a clean Win10 1809+ / Win11 x64 VM is still pending (all manual checklist rows remain pending).
- New build signature/timestamp verification, online cross-check and Release consistency verification are completed; a full new `release.yml` release run remains pending the next owner approval.

## Defects

| ID | Description | Severity | Status |
|---|---|---|---|
| P2-KNOWN-01 | Existing published `v1.0.0` assets differed from download page hashes/sizes; site `download/release.json` 404; Release `SHA256SUMS.txt` differed from current manifest rules | Medium | Resolved (2026-12-30 Release v1.0.0 assets updated to the new build, site synced, verify PASS 37/37) |
| P2-KNOWN-02 | `apps.mibcxb.org` `WinappUpdater/index.template.html` hardcodes 1.0.0 download filenames and is outside this repo; deploy script rejects mismatches after rendering | Low | Still follow up in apps.mibcxb.org (works for current 1.0.0); this repo unchanged |
| P2-KNOWN-03 | `apps.mibcxb.org` `WinappUpdater` template/page described the 1.0.0 build as unsigned/not signed with a code-signing certificate, while this repo's release flow and 1.0.0 artifacts are signed with a self-signed certificate | Medium | Resolved (2026-12-30 online page now accurately describes self-signed mibcxb.org / unknown publisher / SmartScreen; public check found no old misleading wording) |

## Release status and tag decision

- The existing `v1.0.0` tag remains at `61df524` (unmoved); no tag is moved/created/deleted and no new Release is created (existing Release id 487555945 / v1.0.0 assets updated on 2026-12-30 to the signed 1.0.0 rebuild and consistent with the site).
- 1.1.0 hardening commits were fast-forward merged into `master` and pushed (the `feat/1.1.0-hardening` branch is merged; P0/P1/P2 commits include `23092e4`, `ed2e866`, `4c436ba`, `2390e65`, `b44b4d5`, `05b2ce1`, `89b131d`, `d2f0e5e`, `d27adf0`, `5ac92e2`, `32ec259`, `02039c3`, close-out/fix commits include `c1b5fa6`, `a0f7ddd`, `dc77ba6`, `b70a7ca` and subsequent docs-state commit); version stays 1.0.0.
- Current `master` and `origin/master` contain these commits; the feature branch is no longer an unmerged branch. Recommendation: decide the next tag/Release only after owner approval, run a full `release.yml` release and complete manual VM acceptance; consider making the `WinappUpdater` template filenames driven by release.json in apps.mibcxb.org (current 1.0.0 works).

## Conclusion

Local automated acceptance, security-hardening verification, the 2026-12-30 signed rebuild, artifact upload, Release v1.0.0 asset update, public online cross-check and verify-release workflow all passed; manual VM UI acceptance and a real full `release.yml` new release run remain pending. Overall conclusion: **Conditional pass** (code, build, Release assets and online site state verified consistent; manual/new-release flow pending).
