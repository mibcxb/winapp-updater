# Client Acceptance Record

**Language:** [中文](../验收记录.md) · [English](acceptance-record.md)

> Status: Local automated acceptance and P0/P1/P2 security-hardening verification completed. The clean-VM manual UI acceptance in `acceptance-checklist.md`, real GitHub Actions runs, and real SSH upload remain pending. Manual rows below stay "Pending" and are not replaced by automated tests.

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
| Deploy script mandatory signature verification, SHA256SUMS generation/upload, release.json/download-page sync, transactional backup/rollback, staging outside webroot (custom `-RemoteTempDir` inside webroot rejected), missing site repo fails by default | `scripts/deploy-download.ps1` | PowerShell syntax, `-DryRun`, temp-site `-UpdateSiteOnly`, missing-site exit 1, webroot/`..` temp dirs exit 1 | Passed (offline; real upload pending) |
| `catalog_url` HTTPS enforcement (loopback HTTP exception only), reject userinfo/query/fragment/non-index.json | `client/src-tauri/src/net.rs`, `commands.rs`, `catalog/mod.rs` | `net_test.rs`, `commands.rs` unit tests, `fetch_catalog` rejection test | Passed |
| Persistent per-URL rollback anchor outside cache, updated after verification, fail-closed on corruption, in-process synchronization, single `/index.json` suffix strip | `client/src-tauri/src/catalog/mod.rs` | `catalog_test.rs` (first run, equal/newer, old rejected after cache clear, URL isolation, corrupt anchor fail-closed) and unit tests (concurrent updates/downgrade rejection/identity suffix) | Passed |
| New `SECURITY.md` security policy | `SECURITY.md` | Document review | Completed |

### Not executed / pending

- Real GitHub Actions `release.yml` run (PFX import, pinned thumbprint assertion, client e2e, Postgres/Playwright integration, image build/push, Release creation) was not triggered; no push and no tag changes this round.
- Real `verify-release.yml` run was not triggered; a read-only local run against the existing published `v1.0.0` returned FAIL (18/25), detecting existing drift (Release vs site hash/size mismatch, site `/download/release.json` 404, Release `SHA256SUMS.txt` containing unpublished `client.exe` and missing `THIRD-PARTY-NOTICES.txt`). No online data or published Release was modified.
- CI Postgres migration/integration and Playwright crawler integration were not run locally (only `-m "not integration"` unit tests; 3 integration tests deselected); verify in an environment with Postgres/Playwright or CI.
- Real SSH/scp upload and site sync were not executed (only syntax, dry run and temp-site verification as required).
- Manual UI acceptance on a clean Win10 1809+ / Win11 x64 VM was not executed (all manual checklist rows remain pending).
- New signed build/timestamp verification and post-release online consistency verification were not executed; existing local 1.0.0 self-signed artifacts passed signature verification during the deploy dry run with `-AllowSelfSigned`.

## Defects

| ID | Description | Severity | Status |
|---|---|---|---|
| P2-KNOWN-01 | Existing published `v1.0.0` assets differ from download page hashes/sizes; site `download/release.json` 404; Release `SHA256SUMS.txt` differs from current manifest rules | Medium | Pending ops/release handling; reconcile on next release approved by owner |
| P2-KNOWN-02 | `apps.mibcxb.org` `WinappUpdater/index.template.html` hardcodes 1.0.0 download filenames and is outside this repo; deploy script now rejects mismatches after rendering | Low | Follow up in apps.mibcxb.org; this repo unchanged |
| P2-KNOWN-03 | `apps.mibcxb.org` `WinappUpdater` template/page repeatedly says the current 1.0.0 build is not signed with a code-signing certificate / Unsigned build / not signed, while this repo's release flow and local 1.0.0 artifacts are signed with a self-signed code-signing certificate; self-signed must be described accurately, neither as unsigned nor as trusted/verified publisher | Medium | apps.mibcxb.org project manager to update wording; read-only check only, site repo unchanged |

## Release status and tag decision

- The existing `v1.0.0` tag remains at `61df524` (published artifacts). No tag is moved, created, or deleted this round.
- 1.1.0 hardening commits remain on `feat/1.1.0-hardening` (P0: `23092e4`, `ed2e866`; P1: `4c436ba`, `2390e65`, `b44b4d5`, `05b2ce1`; P2: `89b131d`, `d2f0e5e`, `d27adf0`, `5ac92e2`, `32ec259`, `02039c3`; plus a low-risk follow-up commit after `02039c3`: SECURITY.md wording alignment, verify-release required release tag_name check, deploy `-RemoteTempDir` webroot check; see git log / delivery report for its hash); versions stay 1.0.0; not pushed and no 1.1.0 tag/Release created.
- Recommendation: decide the next tag/Release only after owner approval; resolve `P2-KNOWN-01/02` and actually run `release.yml` plus `verify-release.yml` verification before release.

## Conclusion

Local automated acceptance and security-hardening verification passed; manual UI acceptance, real CI release/integration, real SSH upload and online verification remain pending. Overall conclusion: **Conditional pass** (local automation passed; manual and release verification pending).
