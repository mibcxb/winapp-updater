# 按条目数字签名策略 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让全局签名开关开启时，目录中 `signature_required=false` 的官方未签名安装包仍可在 SHA-256 保护下下载安装。

**Architecture:** 在 `verify.rs` 新增纯函数 `signature_policy`，统一判定 Required / Exempt / Skipped / MissingHash；下载与安装命令共用该策略，豁免条目必须有 SHA-256。客户端把 `signature_required` 暴露给 UI 显示“官方未签名”标签；服务端只补 override 布尔校验，不改目录 schema。

**Tech Stack:** Rust/Tauri 2、Svelte/TypeScript、FastAPI/Pytest、PowerShell Authenticode。

**Spec:** `docs/superpowers/specs/2026-12-03-per-entry-signature-policy-design.md`

## Global Constraints

- 全局关闭 `require_signature` 时行为不变：完全跳过签名校验。
- 条目豁免只在全局开启且 `signature_required=false` 时生效，且必须有非空 `sha256`。
- `match.signer_subjects` 非空时视为要求签名，`signature_required=false` 不能豁免。
- size 与 SHA-256 校验顺序和“失败删除文件”规则不变。
- 不新增数据库迁移，不修改目录 JSON schema。
- 所有 UI 文案使用中文。

## Review Focus

- 豁免条目缺少或只有空白 `sha256` 时，必须在发起网络请求前拒绝，并返回 `E_DOWNLOAD_UNVERIFIED`。
- 全局关闭但条目要求签名时，不得因为条目 `true` 而恢复验签。
- 条目 `false` 但配置了 `signer_subjects` 时，必须仍按严格验签处理。
- 下载后到安装前用户切换签名开关时，安装阶段必须按当前设置重新判定策略。
- 7-Zip 演示条目（未签名 + 有哈希）在全局开启时应能下载安装；Chrome/Git 仍要求签名。

---

### Task 1: 签名策略纯函数

**Files:**
- Modify: `client/src-tauri/src/verify.rs`
- Test: `client/src-tauri/tests/verify_install_test.rs`

**Interfaces:**
- Consumes: `crate::types::DownloadInfo`（字段 `signature_required: bool`、`sha256: Option<String>`）。
- Produces: `pub enum SignaturePolicy { Required, Exempt, Skipped, MissingHash }`（`Debug, Clone, Copy, PartialEq, Eq`）与 `pub fn signature_policy(require_signature: bool, download: &DownloadInfo, signer_subjects: &[String]) -> SignaturePolicy`。

- [ ] **Step 1: 写失败测试**

在 `client/src-tauri/tests/verify_install_test.rs` 顶部导入改为：

```rust
use client_lib::types::DownloadInfo;
use client_lib::verify::{
    parse_signature_output, parse_signature_status, signature_policy, signed_by_expected,
    SignatureInfo, SignaturePolicy, SignatureStatus,
};
```

在文件末尾追加：

```rust
fn download(signature_required: bool, sha256: Option<&str>) -> DownloadInfo {
    DownloadInfo {
        kind: "direct".into(),
        url: Some("https://demo.com/a.exe".into()),
        arch: Some("x64".into()),
        file_kind: Some("exe".into()),
        size: None,
        sha256: sha256.map(str::to_string),
        signature_required,
        install_args: None,
    }
}

#[test]
fn signature_policy_follows_global_switch_and_entry_opt_out() {
    let subjects: Vec<String> = vec![];
    assert_eq!(
        signature_policy(true, &download(true, None), &subjects),
        SignaturePolicy::Required
    );
    assert_eq!(
        signature_policy(true, &download(false, Some("abc")), &subjects),
        SignaturePolicy::Exempt
    );
    assert_eq!(
        signature_policy(false, &download(true, None), &subjects),
        SignaturePolicy::Skipped
    );
    assert_eq!(
        signature_policy(false, &download(false, Some("abc")), &subjects),
        SignaturePolicy::Skipped
    );
}

#[test]
fn signature_policy_refuses_unsigned_entry_without_hash() {
    let subjects: Vec<String> = vec![];
    assert_eq!(
        signature_policy(true, &download(false, None), &subjects),
        SignaturePolicy::MissingHash
    );
    assert_eq!(
        signature_policy(true, &download(false, Some("   ")), &subjects),
        SignaturePolicy::MissingHash
    );
}

#[test]
fn pinned_signer_subjects_override_unsigned_exemption() {
    let subjects = vec!["Demo Inc.".to_string()];
    assert_eq!(
        signature_policy(true, &download(false, Some("abc")), &subjects),
        SignaturePolicy::Required
    );
}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cargo test --test verify_install_test`

Expected: 编译失败，提示找不到 `signature_policy` 与 `SignaturePolicy`。

- [ ] **Step 3: 实现策略函数**

在 `client/src-tauri/src/verify.rs` 顶部加入：

```rust
use crate::types::DownloadInfo;
```

在 `SignatureInfo` 定义之后加入：

```rust
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SignaturePolicy {
    /// 必须通过 Authenticode 校验并匹配 signer_subjects。
    Required,
    /// 目录声明官方未签名；跳过验签，但调用方必须已有 SHA-256。
    Exempt,
    /// 用户关闭了全局签名校验。
    Skipped,
    /// 目录声明未签名且没有 SHA-256，禁止下载。
    MissingHash,
}

pub fn signature_policy(
    require_signature: bool,
    download: &DownloadInfo,
    signer_subjects: &[String],
) -> SignaturePolicy {
    if !require_signature {
        return SignaturePolicy::Skipped;
    }
    if download.signature_required || !signer_subjects.is_empty() {
        return SignaturePolicy::Required;
    }
    let has_hash = download
        .sha256
        .as_deref()
        .map(|value| !value.trim().is_empty())
        .unwrap_or(false);
    if has_hash {
        SignaturePolicy::Exempt
    } else {
        SignaturePolicy::MissingHash
    }
}
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cargo test --test verify_install_test`

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add client/src-tauri/src/verify.rs client/src-tauri/tests/verify_install_test.rs
git commit -m "feat(client): add per-entry signature policy"
```

---

### Task 2: 下载与安装应用签名策略

**Files:**
- Modify: `client/src-tauri/src/commands.rs`
- Test: `client/src-tauri/src/commands.rs`（模块内单元测试）

**Interfaces:**
- Consumes: Task 1 的 `SignaturePolicy` 与 `signature_policy`。
- Produces: 私有函数 `fn enforce_signature(path: &Path, policy: SignaturePolicy, signer_subjects: &[String]) -> Result<(), AppError>`；下载命令在 `MissingHash` 时返回 `E_DOWNLOAD_UNVERIFIED`。

- [ ] **Step 1: 写失败测试**

在 `client/src-tauri/src/commands.rs` 末尾追加：

```rust
#[cfg(test)]
mod signature_policy_tests {
    use super::*;

    #[test]
    fn exempt_policy_keeps_file_without_running_authenticode() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        std::fs::write(&path, b"demo").unwrap();
        assert!(enforce_signature(&path, SignaturePolicy::Exempt, &[]).is_ok());
        assert!(path.exists());
    }

    #[test]
    fn skipped_policy_keeps_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        std::fs::write(&path, b"demo").unwrap();
        assert!(enforce_signature(&path, SignaturePolicy::Skipped, &[]).is_ok());
        assert!(path.exists());
    }
}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cargo test --lib signature_policy_tests`

Expected: 编译失败，提示找不到 `enforce_signature` 或未导入 `SignaturePolicy`。

- [ ] **Step 3: 实现策略接线**

在 `client/src-tauri/src/commands.rs` 的 verify 导入中加入 `SignaturePolicy` 与 `signature_policy`：

```rust
use crate::verify::{
    signature_policy, signed_by_expected, verify_signature, SignaturePolicy, SignatureStatus,
};
```

在 `signature_message` 之前加入：

```rust
fn enforce_signature(
    path: &Path,
    policy: SignaturePolicy,
    signer_subjects: &[String],
) -> Result<(), AppError> {
    if policy != SignaturePolicy::Required {
        return Ok(());
    }
    match verify_signature(path) {
        Ok(info) if info.status == SignatureStatus::Valid => {
            if signed_by_expected(&info, signer_subjects) {
                Ok(())
            } else {
                let _ = std::fs::remove_file(path);
                Err(AppError::new(
                    "E_DOWNLOAD_SIGNATURE",
                    "数字签名证书主体与目录声明不一致，文件已删除。",
                ))
            }
        }
        Ok(info) => {
            let _ = std::fs::remove_file(path);
            Err(AppError::new(
                "E_DOWNLOAD_SIGNATURE",
                signature_message(info.status),
            ))
        }
        Err(err) => {
            let _ = std::fs::remove_file(path);
            Err(AppError::new(
                "E_DOWNLOAD_SIGNATURE",
                format!("无法校验数字签名：{err}"),
            ))
        }
    }
}
```

更新 `signature_message` 的 `NotSigned` 文案为：

```rust
SignatureStatus::NotSigned => {
    "安装包没有数字签名，且目录未允许此应用豁免验签；文件已删除。请打开官网手动安装。"
}
```

在 `download_update` 中，把：

```rust
let requires_signature = settings.require_signature || entry.download.signature_required;
```

替换为：

```rust
let policy = signature_policy(
    settings.require_signature,
    &entry.download,
    &entry.match_info.signer_subjects,
);
if policy == SignaturePolicy::MissingHash {
    return Err(AppError::new(
        "E_DOWNLOAD_UNVERIFIED",
        "目录未要求数字签名且缺少 SHA-256，无法安全下载。请打开官网手动安装。",
    ));
}
```

把下载完成后的整个 `if requires_signature { ... }` 块替换为：

```rust
if policy == SignaturePolicy::Required {
    let _ = app.emit(
        "download://state",
        serde_json::json!({ "key": key, "state": "verifying" }),
    );
    if let Err(err) =
        enforce_signature(&path, policy, &entry.match_info.signer_subjects)
    {
        let _ = app.emit(
            "download://state",
            serde_json::json!({ "key": key, "state": "failed" }),
        );
        return Err(err);
    }
}
```

在 `install_update` 中，把：

```rust
let require_signature = {
    let settings = state.settings.lock().unwrap();
    settings.require_signature || entry.download.signature_required
};
```

替换为：

```rust
let require_signature = state.settings.lock().unwrap().require_signature;
```

在 `spawn_blocking` 闭包内，把原来的 `if require_signature { ... }` 块替换为：

```rust
let policy = signature_policy(
    require_signature,
    &entry.download,
    &entry.match_info.signer_subjects,
);
if policy == SignaturePolicy::MissingHash {
    let _ = std::fs::remove_file(&file);
    return Err(AppError::new(
        "E_DOWNLOAD_UNVERIFIED",
        "目录未要求数字签名且缺少 SHA-256，无法安全安装。请打开官网手动安装。",
    ));
}
enforce_signature(&file, policy, &entry.match_info.signer_subjects)?;
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cargo test --lib signature_policy_tests && cargo test --test verify_install_test`

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add client/src-tauri/src/commands.rs
git commit -m "feat(client): honor per-entry signature exemptions"
```

---

### Task 3: UI 暴露未签名标记与设置说明

**Files:**
- Modify: `client/src-tauri/src/orchestrate.rs`
- Modify: `client/src/lib/types.ts`
- Modify: `client/src/routes/+page.svelte`
- Test: `client/src-tauri/tests/orchestrate_test.rs`

**Interfaces:**
- Produces: `UpdatableItem.signature_required: bool`，序列化后由前端 `UpdatableItem.signature_required` 读取。

- [ ] **Step 1: 写失败测试**

在 `client/src-tauri/tests/orchestrate_test.rs` 的 `report.updatable[0].download_type` 断言后追加：

```rust
    assert!(report.updatable[0].signature_required);
```

并在文件末尾追加：

```rust
#[test]
fn report_exposes_unsigned_catalog_entries() {
    let mut e = entry("demo/app", "Demo", "Demo Inc.", "2.0");
    e.download.signature_required = false;
    e.download.sha256 = Some("abc".into());
    let report = build_report(
        &[local("Demo", "1.0", "Demo Inc.")],
        &catalog(vec![e]),
        &BTreeMap::new(),
    );
    assert_eq!(report.updatable.len(), 1);
    assert!(!report.updatable[0].signature_required);
}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cargo test --test orchestrate_test`

Expected: 编译失败，提示 `UpdatableItem` 没有 `signature_required` 字段。

- [ ] **Step 3: 实现字段与界面**

在 `client/src-tauri/src/orchestrate.rs` 的 `UpdatableItem` 中 `pub size: Option<u64>,` 后加入：

```rust
    pub signature_required: bool,
```

在 `to_item` 的 `size: entry.download.size,` 后加入：

```rust
        signature_required: entry.download.signature_required,
```

在 `client/src/lib/types.ts` 的 `UpdatableItem` 中 `size: number | null;` 后加入：

```ts
  signature_required: boolean;
```

在 `client/src/routes/+page.svelte` 的应用标题标签区，`{#if item.size}...{/if}` 后加入：

```svelte
                  {#if item.download_type === "direct" && !item.signature_required}
                    <span
                      class="tag warn"
                      title="目录声明该官方安装包未签名，将使用 SHA-256 校验完整性"
                    >
                      官方未签名
                    </span>
                  {/if}
```

把设置页的：

```svelte
              <span>强制校验安装包数字签名</span>
```

改为：

```svelte
              <span>校验目录要求的数字签名</span>
```

在该 `label` 后加入提示：

```svelte
            <p class="hint">
              目录标记为未签名的官方安装包（如 7-Zip）不会强制验签，但仍须通过 SHA-256；缺少 SHA-256 时不允许直链下载。
            </p>
```

把页面顶部说明中的：

```svelte
        只从官方来源下载安装包。版本、SHA-256 与数字签名校验通过后才会启动安装器。
```

改为：

```svelte
        只从官方来源下载安装包。版本、SHA-256 与目录要求的数字签名校验通过后才会启动安装器。
```

- [ ] **Step 4: 运行测试与构建确认通过**

Run: `cargo test --test orchestrate_test`

Expected: 全部通过。

Run: `npm run build`

Expected: 构建成功，无 TypeScript/Svelte 错误。

- [ ] **Step 5: 提交**

```bash
git add client/src-tauri/src/orchestrate.rs client/src-tauri/tests/orchestrate_test.rs client/src/lib/types.ts client/src/routes/+page.svelte
git commit -m "feat(client): show unsigned catalog entries"
```

---

### Task 4: 服务端 override 类型校验

**Files:**
- Modify: `server/app/api.py`
- Test: `server/tests/test_api.py`

**Interfaces:**
- Consumes: 现有 `_validate_override_patch(app: AppRow, patch: dict) -> None`。
- Produces: `download.signature_required` 非布尔时返回 400；布尔值可正常保存。

- [ ] **Step 1: 写失败测试**

在 `server/tests/test_api.py` 的 `test_override_roundtrip` 后追加：

```python
def test_override_can_mark_download_unsigned(client):
    h = {"X-Admin-Token": "secret"}
    resp = client.put(
        "/api/apps/demo/app/override",
        headers=h,
        json={
            "patch": {"download": {"signature_required": False}},
            "note": "official installer is unsigned",
        },
    )
    assert resp.status_code == 200
    detail = client.get("/api/apps/demo/app", headers=h).json()
    assert detail["override"]["patch"]["download"]["signature_required"] is False
```

在 `test_override_validation_rejects_invalid_patch` 的参数化列表末尾加入：

```python
        ({"download": {"signature_required": "false"}}, "manual"),
```

- [ ] **Step 2: 运行测试确认失败**

Run: `server\.venv\Scripts\python -m pytest tests/test_api.py -k "mark_download_unsigned or invalid_patch" -q`

Expected: 新增正例失败（非布尔值被接受），或参数化用例失败。

- [ ] **Step 3: 实现校验**

在 `server/app/api.py` 的 `_validate_override_patch` 中，`if "download" in patch:` 分支内、`download.type` 校验之后加入：

```python
        if "signature_required" in download and not isinstance(
            download["signature_required"], bool
        ):
            _bad_override("download.signature_required must be a boolean")
```

- [ ] **Step 4: 运行测试确认通过**

Run: `server\.venv\Scripts\python -m pytest tests/test_api.py -q`

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add server/app/api.py server/tests/test_api.py
git commit -m "feat(server): validate signature_required overrides"
```

---

### Task 5: 文档、错误码与端到端验证

**Files:**
- Modify: `docs/详细设计说明书.md:283,294,309,529`
- Modify: `docs/运维手册.md`（3.3 后新增小节）
- Modify: `docs/验收清单.md:21`（拆分未豁免/已豁免场景）
- Modify: `docs/发布检查表.md:15`（增加豁免哈希检查）

**Interfaces:**
- Consumes: 前四个任务的行为。
- Produces: 文档与新策略一致；全量测试与 7-Zip 演示通过。

- [ ] **Step 1: 更新设计文档**

- 5.7 第 5 条改为：校验顺序 size → SHA-256 → 仅当 `settings.require_signature && download.signature_required`（或存在 `signer_subjects`）时校验 Authenticode；`signature_required=false` 且全局开启时必须存在 SHA-256，否则拒绝直链下载并返回 `E_DOWNLOAD_UNVERIFIED`。
- 5.8 设置项“要求签名校验”改为“校验目录要求的数字签名”，补充豁免说明。
- 5.9 表格增加 `E_DOWNLOAD_UNVERIFIED`：目录声明未签名但缺少 SHA-256，提示打开官网。
- 第 11 节风险表把“未签名应用走 landing”改为“可标记 `signature_required=false`，但必须有 SHA-256；无哈希则走 landing”。

- [ ] **Step 2: 更新运维手册**

在 3.3 固定签名主体之后新增：

```markdown
### 3.4 未签名官方安装包

官方安装包确实未签名时，可在 override 中标记豁免。豁免只在客户端全局签名开关开启时生效，且该条目必须有 SHA-256；没有哈希时客户端会拒绝直链下载。

```bash
curl -X PUT -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"patch":{"download":{"signature_required":false}},"note":"官方安装包未签名"}' \
  http://localhost:8000/api/apps/vendor/app/override
curl -X POST -H "X-Admin-Token: $TOKEN" http://localhost:8000/api/publish
```

发布前确认 `GET /api/apps/vendor/app` 返回的 override 已生效，并抽查目录条目的 `download.sha256` 非空。
```

- [ ] **Step 3: 更新验收与发布检查表**

- 验收清单第 4 节把“数字签名无效/未签名”一条拆成两条：
  - 未豁免的未签名包：报错并删除，无“仍要安装”。
  - 已豁免且有 SHA-256 的未签名包：显示“官方未签名”，下载通过哈希校验后可安装。
- 发布检查表在“缺 SHA-256 的已发布 direct 条目…”条目后增加：所有 `signature_required=false` 的条目必须已有 SHA-256；抽查 override 与目录一致。

- [ ] **Step 4: 运行全量检查**

Run: `server\.venv\Scripts\python -m pytest -q -m "not integration"`

Expected: 全部通过。

Run: `server\.venv\Scripts\python -m ruff check app tests ..\scripts && server\.venv\Scripts\python -m ruff format --check app tests ..\scripts`

Expected: 无问题。

Run: `cargo fmt --check && cargo clippy -q --all-targets -- -D warnings && cargo test`

Workdir: `client/src-tauri`

Expected: 全部通过。

Run: `npm run build`

Workdir: `client`

Expected: 构建成功。

- [ ] **Step 5: 端到端验证 7-Zip**

1. 在 `127.0.0.1:18081` 提供 `%LOCALAPPDATA%\winapp-updater\catalog` 静态目录。
2. 启动 API（`STORAGE_ROOT=..\build\public`）并运行 `npm run tauri dev`。
3. 确认设置中“校验目录要求的数字签名”保持开启。
4. 7-Zip 行显示“官方未签名”；点击“下载并安装”，应完成 SHA-256 校验并弹出安装器。
5. Chrome/Git 行不显示该标签；篡改其安装包应触发 `E_DOWNLOAD_HASH` 或 `E_DOWNLOAD_SIGNATURE`。

Expected: 7-Zip 可安装；Chrome/Git 仍受签名策略保护。

- [ ] **Step 6: 提交**

```bash
git add docs/详细设计说明书.md docs/运维手册.md docs/验收清单.md docs/发布检查表.md
git commit -m "docs: document per-entry signature exemptions"
```
