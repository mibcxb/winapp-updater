# 便携应用去重与路径展示 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 同一安装只列一次；不同目录的便携副本全部列出并显示安装路径；便携版只允许下载，不自动安装。

**Architecture:** 扫描阶段给 `LocalApp` 增加 `install_path`，用安装目录做注册表与快捷方式的合并，并只按 exe 路径去重快捷方式。报告阶段给每条本地实例生成 `instance_id` 和 `portable` 标记。UI 用 `instance_id` 作为列表 key，便携版显示路径与“下载安装包/打开下载目录”，不显示自动安装。`install_update` 增加 portable 防线。

**Tech Stack:** Rust/Tauri 2、Svelte/TypeScript、Windows 注册表与快捷方式。

**Spec:** `docs/superpowers/specs/2026-12-03-portable-app-list-design.md`

## Global Constraints

- 注册表条目之间继续按规范化名称去重，不改变现有安装应用行为。
- 快捷方式不再按规范化名称去重；只按“同一 exe 路径”或“位于注册表安装目录内”合并。
- 便携版不调用 `install_update`；后端 `portable=true` 必须返回 `E_INSTALL_PORTABLE`。
- 下载仍走现有的 host/SHA-256/签名策略，不新增绕过。
- 路径比较大小写不敏感，并按路径组件判断前缀。
- 所有 UI 文案使用中文。

## Review Focus

- 注册表条目只有 `InstallLocation`、没有 `DisplayIcon` 时，指向其目录的快捷方式必须被合并（Notepad-- 场景）。
- 同名但位于不同目录的两个便携副本必须都保留，并各自显示路径。
- 同一个 exe 的重复快捷方式只能保留一条。
- 路径前缀 `C:\App` 不能把 `C:\App2` 误判为子目录。
- 便携版点击下载后不得出现自动安装入口；直接调用 `install_update(portable=true)` 必须被拒绝。
- 同一目录条目对应多个本地副本时，前端列表 key 必须唯一，不能触发 Svelte keyed each 冲突。

---

### Task 1: 扫描安装路径与去重规则

**Files:**
- Modify: `client/src-tauri/src/types.rs`
- Modify: `client/src-tauri/src/scan/mod.rs`
- Modify: `client/src-tauri/src/scan/registry.rs`
- Modify: `client/src-tauri/src/scan/shortcuts.rs`
- Modify: `client/src-tauri/src/commands.rs`（`scan_apps`）
- Test: `client/src-tauri/tests/registry_test.rs`
- Test: `client/src-tauri/tests/shortcuts_test.rs`
- Test: `client/src-tauri/tests/orchestrate_test.rs`
- Test: `client/src-tauri/tests/matcher_test.rs`
- Test: `client/src-tauri/tests/e2e_local_test.rs`

**Interfaces:**
- Produces: `LocalApp.install_path: Option<PathBuf>`。
- Produces: `scan::path_key(path: &Path) -> String`（小写、去尾部斜杠）。
- Produces: `build_portable_apps(infos: Vec<ShortcutInfo>, seen_exes: &HashSet<String>, seen_locations: &HashSet<String>) -> (Vec<LocalApp>, usize)`。

- [x] **Step 1: 写失败测试**

在 `client/src-tauri/tests/registry_test.rs` 追加：

```rust
#[test]
fn derives_install_path_from_install_location() {
    let raw = vec![key(
        "Notepad",
        &[
            ("DisplayName", "Notepad-- 版本 3.8.2"),
            ("DisplayVersion", "3.8.2"),
            ("InstallLocation", r"C:\Program Files\Notepad--\"),
        ],
    )];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
    assert_eq!(
        apps[0]
            .install_path
            .as_ref()
            .map(|p| p.to_string_lossy().into_owned()),
        Some(r"C:\Program Files\Notepad--".to_string())
    );
}
```

在 `client/src-tauri/tests/shortcuts_test.rs` 追加：

```rust
#[test]
fn skips_shortcut_inside_registry_install_location() {
    let info = parse_shortcuts_json(
        r#"[{"name":"notepad--","target":"C:\\Program Files\\Notepad--\\Notepad--.exe","company":"Ndd","product":"notepad--","file_version":"3.8.2.0"}]"#,
    );
    let mut locations = HashSet::new();
    locations.insert(r"c:\program files\notepad--".to_string());
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &locations);
    assert!(apps.is_empty());
    assert_eq!(skipped, 1);
}

#[test]
fn does_not_treat_sibling_path_prefix_as_install_child() {
    let info = parse_shortcuts_json(
        r#"[{"name":"Other","target":"C:\\App2\\demo.exe","company":"Demo Inc.","product":"Other","file_version":"1.2.3"}]"#,
    );
    let mut locations = HashSet::new();
    locations.insert(r"c:\app".to_string());
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &locations);
    assert_eq!(apps.len(), 1);
    assert_eq!(skipped, 0);
}

#[test]
fn keeps_same_name_in_different_directories() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"One","target":"C:\\PortableA\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"},
          {"name":"Two","target":"C:\\PortableB\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}
        ]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &HashSet::new());
    assert_eq!(apps.len(), 2);
    assert_eq!(skipped, 0);
    assert_eq!(
        apps[0].install_path.as_ref().map(|p| p.to_string_lossy().into_owned()),
        Some(r"C:\PortableA".to_string())
    );
    assert_eq!(
        apps[1].install_path.as_ref().map(|p| p.to_string_lossy().into_owned()),
        Some(r"C:\PortableB".to_string())
    );
}

#[test]
fn dedupes_shortcuts_with_same_target_path() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"One","target":"C:\\Portable\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"},
          {"name":"Two","target":"c:\\portable\\DEMO.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}
        ]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &HashSet::new());
    assert_eq!(apps.len(), 1);
    assert_eq!(skipped, 1);
}
```

把旧的 `skips_when_normalized_name_already_seen` 和 `dedupes_two_shortcuts_for_same_normalized_product` 删除，并把其余 `build_portable_apps` 调用的第三个参数改为 `&HashSet::new()`（原 `seen_names`）。

在 `client/src-tauri/tests/orchestrate_test.rs`、`matcher_test.rs`、`e2e_local_test.rs` 的 `LocalApp` 字面量中加入：

```rust
        install_path: Some(PathBuf::from(r"C:\Demo")),
```

- [x] **Step 2: 运行测试确认失败**

Run: `cargo test --test registry_test --test shortcuts_test`

Expected: 编译失败，提示 `LocalApp` 缺少 `install_path`，且 `build_portable_apps` 第三参类型不符。

- [x] **Step 3: 实现类型与扫描规则**

在 `client/src-tauri/src/types.rs` 的 `LocalApp` 中加入：

```rust
    pub install_path: Option<PathBuf>,
```

在 `client/src-tauri/src/scan/mod.rs` 中加入：

```rust
use std::path::Path;

pub fn path_key(path: &Path) -> String {
    path.to_string_lossy()
        .trim_end_matches(|c| c == '\\' || c == '/')
        .to_lowercase()
}
```

在 `client/src-tauri/src/scan/registry.rs` 的 `build_apps` 中，计算 `install_path` 并放入 `LocalApp`：

```rust
let install_path = raw
    .values
    .get("InstallLocation")
    .map(|value| value.trim().trim_matches('"'))
    .filter(|value| !value.is_empty())
    .map(PathBuf::from)
    .or_else(|| {
        exe_path.as_ref().map(|path| {
            if path.is_dir() {
                path.clone()
            } else {
                path.parent()
                    .map(Path::to_path_buf)
                    .unwrap_or_else(|| path.clone())
            }
        })
    });
```

需要把文件顶部改为 `use std::path::{Path, PathBuf};`，并在 `LocalApp` 初始化中加入 `install_path`。

在 `client/src-tauri/src/scan/shortcuts.rs` 中：

- 导入 `crate::scan::path_key` 和 `std::path::{Path, PathBuf}`。
- 把 `build_portable_apps` 参数 `seen_names: &HashSet<String>` 改为 `seen_locations: &HashSet<String>`。
- 删除 `seen_names` 克隆与名称判断。
- 在函数开头声明 `let mut seen_portable: HashSet<String> = HashSet::new();`。
- 在循环中计算：

```rust
let target_key = path_key(Path::new(&info.target));
let target_path = Path::new(&target_key);
let inside_install = seen_locations
    .iter()
    .any(|root| target_path.starts_with(Path::new(root)));
if seen_exes.contains(&target_key)
    || inside_install
    || !seen_portable.insert(target_key.clone())
{
    skipped += 1;
    continue;
}
let install_path = Path::new(&info.target)
    .parent()
    .map(Path::to_path_buf);
```

在 `LocalApp` 初始化中加入 `install_path`。

在 `client/src-tauri/src/commands.rs` 的 `scan_apps` 中：

```rust
use crate::scan::path_key;
```

```rust
let seen_exes: HashSet<String> = apps
    .iter()
    .filter_map(|a| a.exe_path.as_ref())
    .map(|p| path_key(p))
    .collect();
let seen_locations: HashSet<String> = apps
    .iter()
    .filter_map(|a| a.install_path.as_ref())
    .map(|p| path_key(p))
    .collect();
...
let (portable, skipped) = build_portable_apps(infos, &seen_exes, &seen_locations);
```

- [x] **Step 4: 运行测试确认通过**

Run: `cargo test --test registry_test --test shortcuts_test --test orchestrate_test --test matcher_test --test e2e_local_test`

Expected: 全部通过。

- [x] **Step 5: 提交**

```bash
git add client/src-tauri/src/types.rs client/src-tauri/src/scan client/src-tauri/src/commands.rs client/src-tauri/tests
git commit -m "feat(client): dedupe installs and keep portable copies"
```

---

### Task 2: 报告实例标识、便携标记与路径

**Files:**
- Modify: `client/src-tauri/src/orchestrate.rs`
- Modify: `client/src/lib/types.ts`
- Test: `client/src-tauri/tests/orchestrate_test.rs`

**Interfaces:**
- Produces: `UpdatableItem.install_path: Option<String>`、`portable: bool`、`instance_id: String`。
- Produces: 前端 `UpdatableItem` 同名 TypeScript 字段。

- [x] **Step 1: 写失败测试**

在 `client/src-tauri/tests/orchestrate_test.rs` 追加：

```rust
#[test]
fn report_marks_portable_items_with_path_and_unique_ids() {
    let mut e = entry("demo/app", "Demo", "Demo Inc.", "2.0");
    e.download.signature_required = false;
    e.download.sha256 = Some("abc".into());

    let mut portable = local("Demo", "1.0", "Demo Inc.");
    portable.source = Source::Shortcut;
    portable.exe_path = Some(PathBuf::from(r"C:\PortableA\demo.exe"));
    portable.install_path = Some(PathBuf::from(r"C:\PortableA"));

    let mut second = portable.clone();
    second.exe_path = Some(PathBuf::from(r"C:\PortableB\demo.exe"));
    second.install_path = Some(PathBuf::from(r"C:\PortableB"));

    let report = build_report(
        &[portable, second],
        &catalog(vec![e]),
        &BTreeMap::new(),
    );
    assert_eq!(report.updatable.len(), 2);
    assert!(report.updatable[0].portable);
    assert_eq!(
        report.updatable[0].install_path.as_deref(),
        Some(r"C:\PortableA")
    );
    assert_eq!(
        report.updatable[1].install_path.as_deref(),
        Some(r"C:\PortableB")
    );
    assert_ne!(
        report.updatable[0].instance_id,
        report.updatable[1].instance_id
    );
}
```

- [x] **Step 2: 运行测试确认失败**

Run: `cargo test --test orchestrate_test`

Expected: 编译失败，提示 `UpdatableItem` 缺少新字段。

- [x] **Step 3: 实现报告字段**

在 `client/src-tauri/src/orchestrate.rs` 的 `UpdatableItem` 中加入：

```rust
    pub install_path: Option<String>,
    pub portable: bool,
    pub instance_id: String,
```

在 `to_item` 中计算：

```rust
let install_path = app
    .install_path
    .as_ref()
    .or(app.exe_path.as_ref())
    .map(|path| path.to_string_lossy().to_string());
let instance_id = format!(
    "{}@{}",
    entry.key,
    install_path
        .as_deref()
        .unwrap_or(&app.name)
        .to_lowercase()
);
```

并在结构体中赋值：

```rust
        install_path,
        portable: app.source == crate::types::Source::Shortcut,
        instance_id,
```

在 `client/src/lib/types.ts` 的 `UpdatableItem` 中加入：

```ts
  install_path: string | null;
  portable: boolean;
  instance_id: string;
```

- [x] **Step 4: 运行测试确认通过**

Run: `cargo test --test orchestrate_test`

Expected: 全部通过。

- [x] **Step 5: 提交**

```bash
git add client/src-tauri/src/orchestrate.rs client/src-tauri/tests/orchestrate_test.rs client/src/lib/types.ts
git commit -m "feat(client): expose portable instances and paths"
```

---

### Task 3: 便携版安装防线与打开下载目录

**Files:**
- Modify: `client/src-tauri/src/commands.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Test: `client/src-tauri/src/commands.rs`（模块内单元测试）

**Interfaces:**
- Produces: `install_update(app, state, key, portable: bool)`；`portable=true` 返回 `E_INSTALL_PORTABLE`。
- Produces: `open_download_dir(state, key) -> Result<(), AppError>`。

- [x] **Step 1: 写失败测试**

在 `client/src-tauri/src/commands.rs` 的测试模块中加入：

```rust
#[test]
fn rejects_portable_install() {
    let err = ensure_install_supported(true).unwrap_err();
    assert_eq!(err.code, "E_INSTALL_PORTABLE");
    assert!(ensure_install_supported(false).is_ok());
}
```

- [x] **Step 2: 运行测试确认失败**

Run: `cargo test --lib rejects_portable_install`

Expected: 编译失败，提示找不到 `ensure_install_supported`。

- [x] **Step 3: 实现防线与命令**

在 `client/src-tauri/src/commands.rs` 中加入：

```rust
fn ensure_install_supported(portable: bool) -> Result<(), AppError> {
    if portable {
        return Err(AppError::new(
            "E_INSTALL_PORTABLE",
            "便携版不支持自动安装，请下载安装包后手动解压覆盖。",
        ));
    }
    Ok(())
}

fn download_dir(data_dir: &Path, key: &str, version: &str) -> PathBuf {
    data_dir
        .join("downloads")
        .join(sanitize_path_component(&key.replace('/', "_")))
        .join(sanitize_path_component(version))
}
```

把 `download_update` 中的目录构造替换为：

```rust
let dir = download_dir(&state.data_dir, &entry.key, &version);
```

把 `install_update` 签名改为：

```rust
pub fn install_update(
    app: AppHandle,
    state: State<'_, AppState>,
    key: String,
    portable: bool,
) -> Result<(), AppError> {
    ensure_install_supported(portable)?;
```

在 `open_log_dir` 后加入：

```rust
#[tauri::command]
pub fn open_download_dir(
    state: State<'_, AppState>,
    key: String,
) -> Result<(), AppError> {
    let catalog = state
        .catalog
        .lock()
        .unwrap()
        .clone()
        .ok_or_else(|| AppError::new("E_OPEN", "catalog not loaded"))?;
    let entry = catalog
        .entries
        .iter()
        .find(|entry| entry.key == key)
        .ok_or_else(|| AppError::new("E_OPEN", "entry not found"))?;
    let version = entry
        .latest
        .version
        .clone()
        .unwrap_or_else(|| "unknown".into());
    let dir = download_dir(&state.data_dir, &entry.key, &version);
    if !dir.exists() {
        return Err(AppError::new(
            "E_OPEN",
            "下载目录不存在，请先下载安装包。",
        ));
    }
    open::that(dir).map_err(|err| AppError::new("E_OPEN", err.to_string()))
}
```

在 `client/src-tauri/src/lib.rs` 的 `invoke_handler` 中注册：

```rust
            commands::open_download_dir,
```

- [x] **Step 4: 运行测试确认通过**

Run: `cargo test --lib rejects_portable_install && cargo test --test verify_install_test`

Expected: 全部通过。

- [x] **Step 5: 提交**

```bash
git add client/src-tauri/src/commands.rs client/src-tauri/src/lib.rs
git commit -m "feat(client): block portable installs and open download folder"
```

---

### Task 4: 前端路径展示与便携版操作

**Files:**
- Modify: `client/src/routes/+page.svelte`
- Modify: `client/src/lib/types.ts`（Task 2 已加字段，如未加则补）

**Interfaces:**
- Consumes: `UpdatableItem.install_path/portable/instance_id`、`LocalApp.install_path`。
- Produces: `openDownloadDir(key)` 与便携版下载状态。

- [x] **Step 1: 更新前端状态与事件**

在 `+page.svelte` 的下载状态监听中，当 `state === "downloaded"` 时记录：

```ts
        downloadedKeys = { ...downloadedKeys, [key]: true };
```

在状态声明区加入：

```ts
  let downloadedKeys: Record<string, boolean> = {};
```

新增函数：

```ts
  function openDownloadDir(key: string) {
    invoke("open_download_dir", { key }).catch((e) => (error = errorText(e)));
  }
```

把 `install` 与 `downloadAndInstall` 改为：

```ts
  async function install(key: string, portable: boolean) {
    installing = { ...installing, [key]: true };
    try {
      await invoke("install_update", { key, portable });
      return true;
    } catch (e) {
      error = errorText(e);
      const next = { ...installing };
      delete next[key];
      installing = next;
      return false;
    }
  }

  async function downloadAndInstall(item: UpdatableItem) {
    if (item.portable) {
      await download(item.key);
      return;
    }
    if (await download(item.key)) {
      await install(item.key, false);
    }
  }
```

把现有按钮调用从 `downloadAndInstall(item.key)` 改为 `downloadAndInstall(item)`。

- [x] **Step 2: 列表 key 与路径/标签**

把 `report.updatable`、`report.up_to_date`、`report.skipped` 的 keyed each 改为 `(item.instance_id)`。

在可更新行的标题标签区加入：

```svelte
                  {#if item.portable}
                    <span class="tag">便携版</span>
                  {/if}
```

在 `app-meta` 中显示路径：

```svelte
                  {#if item.install_path}
                    <span class="dot">·</span>
                    <span class="app-path" title={item.install_path}>{item.install_path}</span>
                  {/if}
```

在 `app-actions` 中，把 `{:else if item.download_url}` 前加入便携版分支：

```svelte
                {:else if item.portable}
                  {#if item.download_url}
                    <button class="btn btn-primary" onclick={() => download(item.key)}>
                      下载安装包
                    </button>
                    {#if downloadedKeys[item.key]}
                      <button class="btn btn-secondary" onclick={() => openDownloadDir(item.key)}>
                        打开下载目录
                      </button>
                    {:else}
                      <button
                        class="btn btn-secondary"
                        onclick={() => openSite(item.download_page || item.official_site)}
                      >
                        官网
                      </button>
                    {/if}
                  {:else}
                    <button
                      class="btn btn-primary"
                      onclick={() => openSite(item.download_page || item.official_site)}
                    >
                      打开下载页
                    </button>
                  {/if}
                  {#if item.latest_version}
                    <button
                      class="btn btn-ghost"
                      onclick={() => skipVersion(item.key, item.latest_version)}
                    >
                      跳过
                    </button>
                  {/if}
```

在未识别行加入便携标签与路径：

```svelte
                <div class="app-title">
                  <strong>{item.local.name}</strong>
                  {#if item.local.source === "shortcut"}
                    <span class="tag">便携版</span>
                  {/if}
                </div>
```

```svelte
                {#if item.local.install_path}
                  <div class="app-path-line" title={item.local.install_path}>
                    {item.local.install_path}
                  </div>
                {/if}
```

在已是最新/已跳过紧凑行，把 `compact-name` 改成两行（名称 + 路径），保持 grid 列数不变：

```svelte
              <span class="compact-name">
                <span>
                  {item.display_name}
                  {#if item.portable}<span class="tag">便携版</span>{/if}
                </span>
                {#if item.install_path}
                  <span class="compact-path" title={item.install_path}>{item.install_path}</span>
                {/if}
              </span>
```

`已跳过` 行同样处理名称部分。

- [x] **Step 3: 增加样式**

在 `<style>` 中加入：

```css
  .app-path,
  .compact-path,
  .app-path-line {
    color: var(--muted);
    font-size: 12px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .app-path {
    max-width: 28ch;
  }

  .compact-name {
    display: flex;
    flex-direction: column;
    gap: 2px;
    overflow: hidden;
  }

  .compact-path {
    max-width: 100%;
  }

  .app-path-line {
    margin-top: 2px;
    max-width: 100%;
  }
```

（如果现有变量名不是 `--muted`，沿用文件里已有的 muted 颜色变量。）

- [x] **Step 4: 运行构建确认通过**

Run: `npm run build`

Expected: 构建成功，无 TypeScript/Svelte 错误。

- [x] **Step 5: 提交**

```bash
git add client/src/routes/+page.svelte client/src/lib/types.ts
git commit -m "feat(client): show portable paths and download-only actions"
```

---

### Task 5: 文档、全量检查与手工验证

**Files:**
- Modify: `docs/详细设计说明书.md`
- Modify: `docs/验收清单.md`
- Modify: `docs/运维手册.md`（如需要）

- [x] **Step 1: 更新设计文档**

- 扫描章节补充：注册表与快捷方式用 `install_path` 合并；快捷方式只按 exe 路径去重；同名不同目录保留。
- UI 章节补充：便携版标签、安装路径、下载安装包/打开下载目录、无自动安装。
- 错误码表增加 `E_INSTALL_PORTABLE`。

- [x] **Step 2: 更新验收清单**

在“扫描”增加：
- 同一安装的注册表条目和桌面快捷方式只出现一次。
- 同名便携副本位于不同目录时全部出现，并显示各自路径。
- 便携版只有“下载安装包”，没有“下载并安装”。

- [x] **Step 3: 全量检查**

Run: `server\.venv\Scripts\python -m pytest -q -m "not integration"`

Run: `server\.venv\Scripts\python -m ruff check app tests ..\scripts && server\.venv\Scripts\python -m ruff format --check app tests ..\scripts`

Run: `cargo fmt --check && cargo clippy -q --all-targets -- -D warnings && cargo test`

Workdir: `client/src-tauri`

Run: `npm run build`

Workdir: `client`

Expected: 全部通过。

- [x] **Step 4: 手工验证**

1. 重新扫描：Notepad-- 只出现一次，路径为 `C:\Program Files\Notepad--`。
2. 便携版行显示“便携版”和路径；没有“下载并安装”。
3. 点击“下载安装包”后出现“打开下载目录”，点击能打开目录。
4. 直接调用 `install_update` 并传 `portable=true` 返回 `E_INSTALL_PORTABLE`（可在测试或调试中验证）。

- [x] **Step 5: 提交**

```bash
git add docs/详细设计说明书.md docs/验收清单.md docs/运维手册.md
git commit -m "docs: document portable app listing and dedup"
```
