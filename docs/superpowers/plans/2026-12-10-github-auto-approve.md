# GitHub 自动批准与内联审批 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** GitHub Release 托管的开源应用在解析后自动批准，并让用户提交列表可直接批准。

**Architecture:** 把判定逻辑放在 `app/site_requests.py`，解析任务在写完结果后调用；批准流程复用 `approve_request`。前端只加内联按钮和标记。

**Tech Stack:** FastAPI, SQLAlchemy, Svelte 5, pytest

**Spec:** `docs/superpowers/specs/2026-12-10-github-auto-approve-design.md`

## Global Constraints

- 自动批准不绕过门控：仍需连续命中与下载校验。
- 自动批准审计 `actor=system`。
- GitHub 应用 hosts 必须包含 `github.com`、`objects.githubusercontent.com`、`release-assets.githubusercontent.com`。

## Review Focus

- 仓库名与显示名不匹配时不能自动批准。
- GitHub 下载重定向域名缺失会导致门控拒绝。
- 内联批准不得改变现有确认与审计行为。

---

### Task 1: 自动批准判定与域名

**Files:**
- Modify: `server/app/site_requests.py`
- Test: `server/tests/test_site_request_pipeline.py`

**Interfaces:**
- Produces: `should_auto_approve(row: SiteRequestRow, result: dict) -> bool`
- Produces: `github_hosts_for(root: str) -> list[str]`

- [ ] **Step 1: Write failing tests** for match, name mismatch, non-GitHub, non-release asset.
- [ ] **Step 2: Run tests; expect failure.**
- [ ] **Step 3: Implement helpers and use github hosts in `approve_request`.**
- [ ] **Step 4: Run tests; expect pass.**
- [ ] **Step 5: Commit.**

### Task 2: 解析任务自动批准

**Files:**
- Modify: `server/app/pipeline.py`
- Test: `server/tests/test_site_request_pipeline.py`

- [ ] **Step 1: Write failing pipeline test** (GitHub release → approved + app + job).
- [ ] **Step 2: Run test; expect failure.**
- [ ] **Step 3: Call auto-approve after status parsed; mark `result.auto_approved`.**
- [ ] **Step 4: Run test; expect pass.**
- [ ] **Step 5: Commit.**

### Task 3: 列表内联批准

**Files:**
- Modify: `management/src/routes/site-requests/+page.svelte`

- [ ] **Step 1: Add inline 批准 button for parsed rows.**
- [ ] **Step 2: Add GitHub 自动 marker from `result.auto_approved`.**
- [ ] **Step 3: `npm run check` and `npm run build`.**
- [ ] **Step 4: Commit.**

### Task 4: Full verification and deploy

- [ ] **Step 1: `pytest -q` full suite.**
- [ ] **Step 2: Build and deploy api + worker.**
- [ ] **Step 3: Verify health and submit a GitHub test request.**
