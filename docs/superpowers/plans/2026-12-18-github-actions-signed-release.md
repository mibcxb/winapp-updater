# GitHub Actions Signed Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Fix repository CI and configure the release workflow to build and publish signed Windows packages on GitHub.

**Architecture:** Repair formatting/lint drift, enable self-signed chain tolerance in the existing release workflow while keeping thumbprint/timestamp enforcement, create repository secrets via the GitHub API, then dispatch the release workflow and verify its artifacts.

**Tech Stack:** GitHub Actions, PowerShell, Rust/Tauri, SvelteKit, Python/Ruff, GitHub REST API.

**Spec:** `docs/superpowers/specs/2026-12-18-github-actions-signed-release-design.md`

## Global Constraints

- Never print or commit secret values, PFX files, passwords or private keys.
- Keep existing self-signed verification strict except certificate-chain trust.
- Do not overwrite site download pages or upload packages to production.

## Review Focus

- Missing or wrong certificate secrets should fail the workflow, not publish unsigned files.
- Timestamp verification must still be required.
- Repository CI must pass before triggering the release.

---

### Task 1: Repair CI checks

**Files:**
- Modify: `client/src-tauri/src/*.rs` (rustfmt only)
- Modify: `server/app/**`, `server/tests/**`, `scripts/generate-third-party-notices.py` (ruff fixes/format)

- [ ] **Step 1: Format Rust sources**
  Run: `cargo fmt --manifest-path src-tauri/Cargo.toml` from `client/`.
- [ ] **Step 2: Fix Ruff lint findings and format Python**
  Fix 10 Ruff findings, then run `ruff format app tests ../scripts` from `server/`.
- [ ] **Step 3: Verify**
  Run `cargo fmt --check`, `cargo clippy -- -D warnings`, `cargo test`, `ruff check`, `ruff format --check`, and `pytest -q -m "not integration"`.
- [ ] **Step 4: Commit**
  Commit CI formatting/lint fixes.

### Task 2: Update release workflow and docs

**Files:**
- Modify: `.github/workflows/release.yml`
- Modify: `docs/签名证书.md`, `docs/en/code-signing.md`

- [ ] **Step 1: Pass `-AllowSelfSigned` in build and verify steps**
  Keep `-Thumbprint $env:WINDOWS_CERT_THUMBPRINT` in both commands.
- [ ] **Step 2: Document self-signed CI behavior**
  Update CI section in both language docs.
- [ ] **Step 3: Verify**
  Confirm YAML contains both flags and `git diff --check` passes.
- [ ] **Step 4: Commit**

### Task 3: Configure GitHub secrets and variable

**Files:** none (GitHub repository settings)

- [ ] **Step 1: Export current self-signed certificate to temporary PFX**
  Use a random strong password; clean up temporary files.
- [ ] **Step 2: Put encrypted secrets via GitHub API**
  `CATALOG_KEYRING_JSON`, `WINDOWS_CERT_PFX_BASE64`, `WINDOWS_CERT_PASSWORD`.
- [ ] **Step 3: Put repository variable**
  `CATALOG_URL=https://apps.mibcxb.org/current/index.json`.
- [ ] **Step 4: Verify names only**
  List secrets/variables through API without printing values.

### Task 4: Dispatch and verify release workflow

**Files:** none unless workflow fixes are required.

- [ ] **Step 1: Push commits to `origin/master`**
- [ ] **Step 2: Dispatch `.github/workflows/release.yml` on `master`**
- [ ] **Step 3: Monitor run to success**
  Inspect failed step if any, fix and rerun.
- [ ] **Step 4: Verify outputs**
  Confirm signed installer, portable ZIP and `SHA256SUMS.txt` artifacts and GitHub Release exist.
