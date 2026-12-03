# 应用卸载 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在每个应用行提供“卸载”：注册表应用运行官方 `UninstallString`，便携版把安装目录和桌面快捷方式移到回收站，确认后执行并复扫。

**Architecture:** 扫描阶段保存 `UninstallString` 和本地实例 ID；`AppState` 保存最近一次扫描结果，卸载命令只按实例 ID 查找，不接受前端传入路径/命令。新增 `uninstall.rs` 负责命令解析、PowerShell 启动、便携版路径安全检查和回收站脚本。UI 增加直接“卸载”按钮、确认弹窗和卸载中状态。

**Tech Stack:** Rust/Tauri 2、Svelte/TypeScript、PowerShell、Windows 注册表。

**Spec:** `docs/superpowers/specs/2026-12-03-uninstall-design.md`

## Global Constraints

- 注册表应用只运行自身登记的 `UninstallString`，不添加 `/S`、`/quiet`、`/qn` 等静默参数。
- 便携版只移到回收站，不永久删除；回收站失败不回退为强删。
- 前端只能传 `local_id`；后端从最近扫描结果查找，禁止接受任意路径或命令。
- 便携版目录命中安全拒绝规则时返回 `E_UNINSTALL_UNSAFE`。
- 卸载前必须弹确认框；结束后成功后复扫，失败不复扫。
- 所有 UI 文案使用中文。

## Review Focus

- 无 `UninstallString` 的注册表应用不显示卸载按钮；便携版无 `install_path` 也不显示。
- 带引号/不带引号但含空格的 `UninstallString` 必须正确拆成程序和参数。
- MSI、`rundll32`、`cmd` 形式的卸载命令不能被破坏，不能添加静默参数。
- 便携版路径为盘符根、Windows、Program Files、用户目录根、本应用数据、注册表安装目录的父/子目录时必须拒绝。
- 同一目录下的多个本地实例必须有唯一 `local_id`，卸载只影响选中的实例。
- 卸载事件成功后复扫；取消 UAC 或卸载器非零退出时保留应用并显示错误。

---

### Task 1: 扫描保存卸载信息与本地实例 ID

**Files:**
- Modify: `client/src-tauri/src/types.rs`
- Modify: `client/src-tauri/src/scan/registry.rs`
- Modify: `client/src-tauri/src/scan/shortcuts.rs`
- Test: `client/src-tauri/tests/registry_test.rs`
- Test: `client/src-tauri/tests/shortcuts_test.rs`
- Test: `client/src-tauri/tests/orchestrate_test.rs`
- Test: `client/src-tauri/tests/matcher_test.rs`
- Test: `client/src-tauri/tests/e2e_local_test.rs`

**Interfaces:**
- Produces: `LocalApp.uninstall_string: Option<String>`、`LocalApp.local_id: String`。
- `local_id` 由 `crate::scan::path_key` 生成，优先 exe 路径，其次安装目录，最后规范化名称。

- [ ] **Step 1: 写失败测试**

在 `client/src-tauri/tests/registry_test.rs` 追加：

```rust
#[test]
fn captures_uninstall_string_and_local_id() {
    let raw = vec![key(
        "Demo",
        &[
            ("DisplayName", "Demo App"),
            ("DisplayVersion", "1.0"),
            ("InstallLocation", r"C:\Program Files\Demo"),
            (
                "UninstallString",
                r#""C:\Program Files\Demo\uninstall.exe" /S"#,
            ),
        ],
    )];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
    assert_eq!(
        apps[0].uninstall_string.as_deref(),
        Some(r#""C:\Program Files\Demo\uninstall.exe" /S"#)
    );
    assert_eq!(apps[0].local_id, r"c:\program files\demo");
}
```

在 `client/src-tauri/tests/shortcuts_test.rs` 的 `keeps_same_name_in_different_directories` 中断言：

```rust
    assert_eq!(apps[0].local_id, r"c:\portablea\demo.exe");
    assert_eq!(apps[1].local_id, r"c:\portableb\demo.exe");
    assert!(apps[0].uninstall_string.is_none());
```

在 `client/src-tauri/tests/orchestrate_test.rs`、`matcher_test.rs`、`e2e_local_test.rs` 的 `LocalApp` 字面量中补：

```rust
        uninstall_string: None,
        local_id: "c:\\demo\\demo.exe".into(),
```

（`matcher_test` 的 `local_id` 写 `"c:\\program files\\app\\demo.exe".into()` 即可。）

- [ ] **Step 2: 运行测试确认失败**

Run: `cargo test --test registry_test --test shortcuts_test`

Expected: 编译失败，提示 `LocalApp` 缺少 `uninstall_string` 或 `local_id`。

- [ ] **Step 3: 实现字段**

在 `client/src-tauri/src/types.rs` 的 `LocalApp` 中加入：

```rust
    pub uninstall_string: Option<String>,
    pub local_id: String,
```

在 `client/src-tauri/src/scan/registry.rs` 的 `build_apps` 中，计算：

```rust
let uninstall_string = raw
    .values
    .get("UninstallString")
    .map(|value| value.trim().to_string())
    .filter(|value| !value.is_empty());
let local_id = exe_path
    .as_ref()
    .or(install_path.as_ref())
    .map(|path| crate::scan::path_key(path))
    .unwrap_or_else(|| crate::matcher::normalize(&name));
```

并在 `LocalApp` 初始化中加入 `uninstall_string`、`local_id`。

在 `client/src-tauri/src/scan/shortcuts.rs` 的 `LocalApp` 初始化中加入：

```rust
            uninstall_string: None,
            local_id: target_key,
```

注意 `target_key` 在循环中已生成，且已被 `seen_portable.insert(target_key.clone())` 保留；初始化时使用 `target_key.clone()` 避免移动后无法继续使用（如编译器报移动错误）。

- [ ] **Step 4: 运行测试确认通过**

Run: `cargo test --test registry_test --test shortcuts_test --test orchestrate_test --test matcher_test --test e2e_local_test`

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add client/src-tauri/src/types.rs client/src-tauri/src/scan/registry.rs client/src-tauri/src/scan/shortcuts.rs client/src-tauri/tests
git commit -m "feat(client): capture uninstall metadata during scan"
```

---

### Task 2: 卸载命令解析、便携版安全检查与 PowerShell 脚本

**Files:**
- Modify: `client/src-tauri/src/error.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/src/uninstall.rs`
- Test: `client/src-tauri/tests/uninstall_test.rs`

**Interfaces:**
- Produces: `uninstall::parse_uninstall_command(raw: &str) -> Option<UninstallCommand>`。
- Produces: `uninstall::install_command` 不适用；使用 `uninstall::uninstaller_command(program: &str, args: Option<&str>) -> (String, Vec<String>)`。
- Produces: `uninstall::launch_uninstaller(program: &str, args: Option<&str>) -> Result<(), UninstallError>`。
- Produces: `uninstall::is_safe_portable_path(dir: &Path, registry_installs: &[PathBuf], data_dir: &Path) -> Result<(), String>`。
- Produces: `uninstall::run_portable_uninstall(dir: &Path) -> Result<(), UninstallError>`。
- Produces: `UninstallError`，错误码 `E_UNINSTALL_*`。

- [ ] **Step 1: 写失败测试**

创建 `client/src-tauri/tests/uninstall_test.rs`：

```rust
use std::path::{Path, PathBuf};

use client_lib::error::UninstallError;
use client_lib::uninstall::{
    is_safe_portable_path, parse_uninstall_command, portable_uninstall_script,
    uninstaller_command,
};

#[test]
fn uninstall_errors_map_to_specific_codes() {
    assert_eq!(UninstallError::Missing.code(), "E_UNINSTALL_MISSING");
    assert_eq!(UninstallError::Unsafe("x".into()).code(), "E_UNINSTALL_UNSAFE");
    assert_eq!(UninstallError::Launch("x".into()).code(), "E_UNINSTALL_LAUNCH");
    assert_eq!(UninstallError::UacCancelled.code(), "E_UNINSTALL_UAC_CANCELLED");
    assert_eq!(UninstallError::Exit(5).code(), "E_UNINSTALL_EXIT");
    assert_eq!(UninstallError::Io("x".into()).code(), "E_UNINSTALL_IO");
}

#[test]
fn parses_quoted_and_unquoted_uninstall_commands() {
    let quoted = parse_uninstall_command(r#""C:\Program Files\Demo\uninstall.exe" /S"#).unwrap();
    assert_eq!(quoted.program, r"C:\Program Files\Demo\uninstall.exe");
    assert_eq!(quoted.args.as_deref(), Some("/S"));

    let unquoted = parse_uninstall_command(r"C:\Program Files\Demo\uninstall.exe /S").unwrap();
    assert_eq!(unquoted.program, r"C:\Program Files\Demo\uninstall.exe");
    assert_eq!(unquoted.args.as_deref(), Some("/S"));

    let msi = parse_uninstall_command("MsiExec.exe /I{1234}").unwrap();
    assert_eq!(msi.program, "MsiExec.exe");
    assert_eq!(msi.args.as_deref(), Some("/I{1234}"));

    assert!(parse_uninstall_command("   ").is_none());
}

#[test]
fn builds_interactive_uninstall_command() {
    let (program, args) = uninstaller_command(r"C:\Demo\uninstall.exe", Some("/S"));
    assert_eq!(program, "powershell");
    let script = args.join(" ");
    assert!(script.contains("Start-Process"));
    assert!(script.contains("-Verb RunAs"));
    assert!(script.contains("-Wait"));
    assert!(!script.contains("/quiet"));
    assert!(!script.contains("/qn"));
}

#[test]
fn portable_script_uses_recycle_bin_and_removes_shortcuts() {
    let script = portable_uninstall_script(Path::new(r"C:\Portable\Demo"));
    assert!(script.contains("SendToRecycleBin"));
    assert!(script.contains(r"C:\Portable\Demo"));
    assert!(script.contains("StartsWith"));
}

#[test]
fn portable_path_safety_rejects_dangerous_locations() {
    let data_dir = PathBuf::from(r"C:\Users\chenxb\AppData\Local\winapp-updater");
    let installs = vec![PathBuf::from(r"C:\Portable\Installed")];

    assert!(is_safe_portable_path(Path::new(r"C:\Portable\App"), &installs, &data_dir).is_ok());
    assert!(is_safe_portable_path(Path::new(r"C:\"), &installs, &data_dir).is_err());
    assert!(is_safe_portable_path(Path::new(r"C:\Portable"), &installs, &data_dir).is_err());
    assert!(is_safe_portable_path(Path::new(r"C:\Windows\Temp\App"), &installs, &data_dir).is_err());
    assert!(is_safe_portable_path(Path::new(r"C:\Portable\Installed\bin"), &installs, &data_dir).is_err());
    assert!(is_safe_portable_path(Path::new(r"C:\Portable"), &[PathBuf::from(r"C:\Portable\App")], &data_dir).is_err());
    assert!(is_safe_portable_path(Path::new(r"C:\Portable\App2"), &installs, &data_dir).is_ok());
}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cargo test --test uninstall_test`

Expected: 编译失败，提示 `client_lib::uninstall` 不存在。

- [ ] **Step 3: 实现错误类型和模块**

在 `client/src-tauri/src/error.rs` 中加入：

```rust
#[derive(Debug, thiserror::Error)]
pub enum UninstallError {
    #[error("找不到卸载命令或应用实例，请重新扫描。")]
    Missing,
    #[error("已阻止不安全的卸载路径：{0}")]
    Unsafe(String),
    #[error("启动卸载程序失败：{0}")]
    Launch(String),
    #[error("已取消管理员授权，应用未卸载。")]
    UacCancelled,
    #[error("卸载程序退出码 {0}")]
    Exit(i32),
    #[error("卸载失败：{0}")]
    Io(String),
}

impl UninstallError {
    pub fn code(&self) -> &'static str {
        match self {
            UninstallError::Missing => "E_UNINSTALL_MISSING",
            UninstallError::Unsafe(_) => "E_UNINSTALL_UNSAFE",
            UninstallError::Launch(_) => "E_UNINSTALL_LAUNCH",
            UninstallError::UacCancelled => "E_UNINSTALL_UAC_CANCELLED",
            UninstallError::Exit(_) => "E_UNINSTALL_EXIT",
            UninstallError::Io(_) => "E_UNINSTALL_IO",
        }
    }
}
```

创建 `client/src-tauri/src/uninstall.rs`，实现：

```rust
use std::path::{Path, PathBuf};
use std::process::Command;

use crate::error::UninstallError;
use crate::scan::path_key;

pub struct UninstallCommand {
    pub program: String,
    pub args: Option<String>,
}

pub fn parse_uninstall_command(raw: &str) -> Option<UninstallCommand> {
    let raw = raw.trim();
    if raw.is_empty() {
        return None;
    }
    if let Some(rest) = raw.strip_prefix('"') {
        let end = rest.find('"')?;
        let program = rest[..end].trim();
        if program.is_empty() {
            return None;
        }
        let args = rest[end + 1..].trim();
        return Some(UninstallCommand {
            program: program.to_string(),
            args: (!args.is_empty()).then(|| args.to_string()),
        });
    }
    let lower = raw.to_ascii_lowercase();
    let mut search = 0;
    while let Some(pos) = lower[search..].find(".exe") {
        let end = search + pos + 4;
        if end == raw.len() || raw.as_bytes()[end].is_ascii_whitespace() {
            let program = raw[..end].trim().trim_matches('"');
            if program.is_empty() {
                return None;
            }
            let args = raw[end..].trim();
            return Some(UninstallCommand {
                program: program.to_string(),
                args: (!args.is_empty()).then(|| args.to_string()),
            });
        }
        search = end;
    }
    let mut parts = raw.splitn(2, char::is_whitespace);
    let program = parts.next()?.trim();
    let args = parts.next().unwrap_or("").trim();
    if program.is_empty() {
        return None;
    }
    Some(UninstallCommand {
        program: program.to_string(),
        args: (!args.is_empty()).then(|| args.to_string()),
    })
}

fn ps_literal(value: &str) -> String {
    value.replace('\'', "''")
}

pub fn uninstaller_command(program: &str, args: Option<&str>) -> (String, Vec<String>) {
    let program = ps_literal(program);
    let launch = match args.filter(|value| !value.trim().is_empty()) {
        Some(args) => format!(
            "-FilePath ([Environment]::ExpandEnvironmentVariables('{program}')) \
             -ArgumentList ([Environment]::ExpandEnvironmentVariables('{}')) -Verb RunAs -Wait",
            ps_literal(args)
        ),
        None => format!(
            "-FilePath ([Environment]::ExpandEnvironmentVariables('{program}')) -Verb RunAs -Wait"
        ),
    };
    let script = format!(
        "$ErrorActionPreference = 'Stop'; try {{ Start-Process {launch} }} \
         catch {{ if ($_.Exception.Message -match 'cancel|取消') {{ exit 1223 }}; throw }}"
    );
    (
        "powershell".into(),
        vec![
            "-NoProfile".into(),
            "-NonInteractive".into(),
            "-Command".into(),
            script,
        ],
    )
}

pub fn launch_uninstaller(program: &str, args: Option<&str>) -> Result<(), UninstallError> {
    let (program, args) = uninstaller_command(program, args);
    let output = Command::new(program)
        .args(args)
        .output()
        .map_err(|err| UninstallError::Launch(err.to_string()))?;
    if output.status.success() {
        return Ok(());
    }
    match output.status.code() {
        Some(1223) => Err(UninstallError::UacCancelled),
        Some(code) => Err(UninstallError::Exit(code)),
        None => Err(UninstallError::Launch("uninstaller terminated without exit code".into())),
    }
}

const PORTABLE_SCRIPT: &str = r#"$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName Microsoft.VisualBasic
$dir = '__DIR__'
$prefix = $dir.TrimEnd('\') + '\'
$shell = New-Object -ComObject WScript.Shell
foreach ($desktop in @("$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop")) {
  if (Test-Path -LiteralPath $desktop) {
    Get-ChildItem -LiteralPath $desktop -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object {
      $target = $shell.CreateShortcut($_.FullName).TargetPath
      if ($target -and $target.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($_.FullName, [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs, [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin)
      }
    }
  }
}
[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($dir, [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs, [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin)
"#;

pub fn portable_uninstall_script(dir: &Path) -> String {
    PORTABLE_SCRIPT.replace("__DIR__", &ps_literal(&dir.to_string_lossy()))
}

pub fn run_portable_uninstall(dir: &Path) -> Result<(), UninstallError> {
    let script = portable_uninstall_script(dir);
    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", &script])
        .output()
        .map_err(|err| UninstallError::Launch(err.to_string()))?;
    if output.status.success() {
        Ok(())
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr);
        Err(UninstallError::Io(stderr.trim().to_string()))
    }
}

fn under(path: &Path, root: &Path) -> bool {
    let path = PathBuf::from(path_key(path));
    let root = PathBuf::from(path_key(root));
    !root.as_os_str().is_empty() && path.starts_with(&root)
}

fn same(path: &Path, root: &Path) -> bool {
    path_key(path) == path_key(root)
}

pub fn is_safe_portable_path(
    dir: &Path,
    registry_installs: &[PathBuf],
    data_dir: &Path,
) -> Result<(), String> {
    if !dir.is_absolute() {
        return Err("安装目录不是绝对路径".into());
    }
    if dir.components().count() < 4 {
        return Err("安装目录层级过浅，已阻止".into());
    }
    for key in [
        "SystemRoot",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramData",
    ] {
        if let Ok(value) = std::env::var(key) {
            if !value.trim().is_empty() && under(dir, Path::new(&value)) {
                return Err(format!("安装目录位于系统目录：{key}"));
            }
        }
    }
    for key in ["USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "PUBLIC"] {
        if let Ok(value) = std::env::var(key) {
            if !value.trim().is_empty() && same(dir, Path::new(&value)) {
                return Err(format!("安装目录是系统用户目录：{key}"));
            }
        }
    }
    for key in ["USERPROFILE", "PUBLIC"] {
        if let Ok(value) = std::env::var(key) {
            let desktop = Path::new(&value).join("Desktop");
            if same(dir, &desktop) {
                return Err("安装目录是桌面目录".into());
            }
        }
    }
    if under(dir, data_dir) {
        return Err("安装目录属于本应用数据目录".into());
    }
    for install in registry_installs {
        if under(dir, install) || under(install, dir) {
            return Err("安装目录与已安装应用重叠".into());
        }
    }
    Ok(())
}
```

在 `client/src-tauri/src/lib.rs` 中加入 `pub mod uninstall;`。

- [ ] **Step 4: 运行测试确认通过**

Run: `cargo test --test uninstall_test`

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add client/src-tauri/src/error.rs client/src-tauri/src/lib.rs client/src-tauri/src/uninstall.rs client/src-tauri/tests/uninstall_test.rs
git commit -m "feat(client): add uninstall command parsing and portable safety"
```

---

### Task 3: 保存扫描结果并实现卸载命令

**Files:**
- Modify: `client/src-tauri/src/commands.rs`
- Modify: `client/src-tauri/src/lib.rs`

**Interfaces:**
- Produces: `AppState.apps: Mutex<Vec<LocalApp>>`。
- Produces: `uninstall_app(app, state, local_id) -> Result<(), AppError>`，事件 `uninstall://result`。
- Produces: `scan_apps(state)` 与 `check_updates` 每次扫描后保存 `apps`。

- [ ] **Step 1: 实现 AppState 与卸载命令**

在 `commands.rs` 的 `AppState` 中加入：

```rust
    pub apps: Mutex<Vec<LocalApp>>,
```

在 `AppState::new` 中加入 `apps: Mutex::new(Vec::new())`。

把当前 `scan_apps` 的函数体提取为 `fn scan_local_apps() -> Result<ScanResult, AppError>`，并让命令保存结果：

```rust
#[tauri::command]
pub fn scan_apps(state: State<'_, AppState>) -> Result<ScanResult, AppError> {
    let scan = scan_local_apps()?;
    *state.apps.lock().unwrap() = scan.apps.clone();
    Ok(scan)
}
```

在 `check_updates` 的两个分支中，把 `let scan = scan_apps()?;` 改为 `let scan = scan_local_apps()?;`，并在扫描后保存：

```rust
        *state.apps.lock().unwrap() = scan.apps.clone();
```

加入命令：

```rust
#[tauri::command]
pub fn uninstall_app(
    app: AppHandle,
    state: State<'_, AppState>,
    local_id: String,
) -> Result<(), AppError> {
    let (target, registry_installs, data_dir) = {
        let apps = state.apps.lock().unwrap();
        let target = apps
            .iter()
            .find(|item| item.local_id == local_id)
            .cloned()
            .ok_or_else(|| AppError::new("E_UNINSTALL_MISSING", "请先重新扫描应用列表"))?;
        let registry_installs: Vec<PathBuf> = apps
            .iter()
            .filter(|item| item.source == crate::types::Source::Registry)
            .filter_map(|item| item.install_path.clone())
            .collect();
        (target, registry_installs, state.data_dir.clone())
    };

    let handle = app.clone();
    let event_id = local_id.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let result = match target.source {
            crate::types::Source::Registry => {
                match target.uninstall_string.as_deref().and_then(crate::uninstall::parse_uninstall_command) {
                    Some(command) => {
                        crate::uninstall::launch_uninstaller(&command.program, command.args.as_deref())
                    }
                    None => Err(crate::error::UninstallError::Missing),
                }
            }
            crate::types::Source::Shortcut => {
                let Some(dir) = target.install_path.as_deref() else {
                    return emit_uninstall_result(
                        &handle,
                        event_id,
                        Err(crate::error::UninstallError::Missing),
                    );
                };
                match crate::uninstall::is_safe_portable_path(dir, &registry_installs, &data_dir) {
                    Ok(()) if dir.is_dir() => crate::uninstall::run_portable_uninstall(dir),
                    Ok(()) => Err(crate::error::UninstallError::Io("安装目录不存在".into())),
                    Err(reason) => Err(crate::error::UninstallError::Unsafe(reason)),
                }
            }
        };
        emit_uninstall_result(&handle, event_id, result);
    });
    Ok(())
}

fn emit_uninstall_result(
    app: &AppHandle,
    local_id: String,
    result: Result<(), crate::error::UninstallError>,
) {
    let payload = match result {
        Ok(()) => serde_json::json!({
            "local_id": local_id,
            "ok": true,
            "code": null,
            "message": null,
            "rescan": true,
        }),
        Err(err) => serde_json::json!({
            "local_id": local_id,
            "ok": false,
            "code": err.code(),
            "message": err.to_string(),
            "rescan": false,
        }),
    };
    let _ = app.emit("uninstall://result", payload);
}
```

在 `lib.rs` 的 `invoke_handler` 注册 `commands::uninstall_app`。

- [ ] **Step 2: 运行测试确认通过**

Run: `cargo test --lib && cargo test --test uninstall_test`

Expected: 全部通过。

- [ ] **Step 3: 提交**

```bash
git add client/src-tauri/src/commands.rs client/src-tauri/src/lib.rs
git commit -m "feat(client): add uninstall command and scan cache"
```

---

### Task 4: 报告暴露卸载能力

**Files:**
- Modify: `client/src-tauri/src/orchestrate.rs`
- Modify: `client/src/lib/types.ts`
- Test: `client/src-tauri/tests/orchestrate_test.rs`

**Interfaces:**
- Produces: `UpdatableItem.local_id: String`、`can_uninstall: bool`。
- 前端 `UpdatableItem` 同名字段；`LocalApp` 增加 `uninstall_string`、`local_id`。

- [ ] **Step 1: 写失败测试**

在 `orchestrate_test.rs` 追加：

```rust
#[test]
fn report_exposes_uninstall_capability() {
    let mut registry = local("Demo", "1.0", "Demo Inc.");
    registry.uninstall_string = Some(r#""C:\Demo\uninstall.exe""#.into());

    let mut portable = local("Demo", "1.0", "Demo Inc.");
    portable.source = Source::Shortcut;
    portable.exe_path = Some(PathBuf::from(r"C:\Portable\demo.exe"));
    portable.install_path = Some(PathBuf::from(r"C:\Portable"));
    portable.local_id = r"c:\portable\demo.exe".into();

    let report = build_report(
        &[registry, portable],
        &catalog(vec![entry("demo/app", "Demo", "Demo Inc.", "2.0")]),
        &BTreeMap::new(),
    );
    assert_eq!(report.updatable.len(), 2);
    assert!(report.updatable.iter().all(|item| item.can_uninstall));
    assert_ne!(report.updatable[0].local_id, report.updatable[1].local_id);
}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cargo test --test orchestrate_test`

Expected: 编译失败，提示 `UpdatableItem` 缺少 `local_id` 或 `can_uninstall`。

- [ ] **Step 3: 实现报告字段**

在 `UpdatableItem` 中加入：

```rust
    pub local_id: String,
    pub can_uninstall: bool,
```

在 `to_item` 中赋值：

```rust
        local_id: app.local_id.clone(),
        can_uninstall: app.uninstall_string.is_some()
            || (app.source == Source::Shortcut && app.install_path.is_some()),
```

在 `client/src/lib/types.ts` 的 `LocalApp` 中加入：

```ts
  uninstall_string: string | null;
  local_id: string;
```

在 `UpdatableItem` 中加入：

```ts
  local_id: string;
  can_uninstall: boolean;
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cargo test --test orchestrate_test`

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add client/src-tauri/src/orchestrate.rs client/src-tauri/tests/orchestrate_test.rs client/src/lib/types.ts
git commit -m "feat(client): expose uninstall capability in report"
```

---

### Task 5: 前端卸载按钮、确认框与状态

**Files:**
- Modify: `client/src/routes/+page.svelte`

**Interfaces:**
- Consumes: `UpdatableItem.local_id/can_uninstall`、`LocalApp.local_id/uninstall_string/install_path/source`。
- Produces: `uninstall_app` 调用、`uninstall://result` 监听、确认弹窗。

- [ ] **Step 1: 增加状态与事件**

在状态区加入：

```ts
  type UninstallTarget = {
    localId: string;
    name: string;
    publisher: string | null;
    path: string | null;
    portable: boolean;
  };
  let uninstallTarget: UninstallTarget | null = null;
  let uninstalling: Record<string, boolean> = {};
```

在 `onMount` 中加入监听：

```ts
    await listen<{
      local_id: string;
      ok: boolean;
      code: string | null;
      message: string | null;
      rescan: boolean;
    }>("uninstall://result", (event) => {
      const { local_id, ok, message, rescan } = event.payload;
      const next = { ...uninstalling };
      delete next[local_id];
      uninstalling = next;
      if (!ok) {
        error = message ?? "卸载失败";
        return;
      }
      if (rescan) {
        void refresh(false);
      }
    });
```

加入函数：

```ts
  function canUninstallLocal(local: UnidentifiedItem["local"]) {
    return local.source === "registry"
      ? !!local.uninstall_string
      : !!local.install_path;
  }

  function askUninstall(
    localId: string,
    name: string,
    publisher: string | null,
    path: string | null,
    portable: boolean,
  ) {
    uninstallTarget = { localId, name, publisher, path, portable };
  }

  async function confirmUninstall() {
    if (!uninstallTarget) return;
    const target = uninstallTarget;
    uninstallTarget = null;
    uninstalling = { ...uninstalling, [target.localId]: true };
    try {
      await invoke("uninstall_app", { localId: target.localId });
    } catch (e) {
      error = errorText(e);
      const next = { ...uninstalling };
      delete next[target.localId];
      uninstalling = next;
    }
  }
```

- [ ] **Step 2: 添加按钮**

可更新行：在下载/安装/跳过之后加入：

```svelte
                  {#if item.can_uninstall}
                    <button
                      class="btn btn-ghost danger-text"
                      onclick={() =>
                        askUninstall(
                          item.local_id,
                          item.display_name,
                          null,
                          item.install_path,
                          item.portable,
                        )}
                    >
                      卸载
                    </button>
                  {/if}
```

并在动作区最前加入卸载中状态：

```svelte
                {:else if uninstalling[item.local_id]}
                  <span class="installing"><span class="spinner" aria-hidden="true"></span>卸载中…</span>
```

未识别行：在“提交官网”后加入：

```svelte
                {#if canUninstallLocal(item.local)}
                  <button
                    class="btn btn-ghost danger-text"
                    onclick={() =>
                      askUninstall(
                        item.local.local_id,
                        item.local.name,
                        item.local.publisher,
                        item.local.install_path,
                        item.local.source === "shortcut",
                      )}
                  >
                    卸载
                  </button>
                {/if}
```

已是最新/已跳过紧凑行：把按钮包进 `.compact-actions`，并加入卸载：

```svelte
              <span class="compact-actions">
                <button class="link-btn" onclick={() => openSite(item.official_site)}>官网</button>
                {#if item.can_uninstall}
                  <button
                    class="link-btn danger-text"
                    onclick={() =>
                      askUninstall(
                        item.local_id,
                        item.display_name,
                        null,
                        item.install_path,
                        item.portable,
                      )}
                  >
                    卸载
                  </button>
                {/if}
              </span>
```

已跳过行的 `.compact-actions` 放“取消跳过”和“卸载”。

- [ ] **Step 3: 添加确认弹窗**

在提交官网弹窗之后加入：

```svelte
  {#if uninstallTarget}
    <div class="drawer-backdrop" role="presentation">
      <div class="modal" role="dialog" aria-modal="true" aria-label="确认卸载">
        <header class="drawer-head">
          <h2>卸载应用</h2>
          <button class="icon-btn" aria-label="关闭卸载" onclick={() => (uninstallTarget = null)}>×</button>
        </header>
        <div class="modal-body">
          <p class="hint">
            应用：<strong>{uninstallTarget.name}</strong>
            {#if uninstallTarget.publisher} · {uninstallTarget.publisher}{/if}
          </p>
          {#if uninstallTarget.portable}
            <p class="danger-note">
              将把 <code>{uninstallTarget.path ?? "未知目录"}</code> 整个目录和指向它的桌面快捷方式移到回收站，可从回收站恢复。
            </p>
          {:else}
            <p class="hint">
              将启动应用登记的官方卸载程序，可能需要管理员权限；取消 UAC 不会卸载，应用不会使用静默参数。
            </p>
          {/if}
        </div>
        <footer class="drawer-foot">
          <button class="btn btn-ghost" onclick={() => (uninstallTarget = null)}>取消</button>
          <button class="btn btn-danger" onclick={confirmUninstall}>确认卸载</button>
        </footer>
      </div>
    </div>
  {/if}
```

- [ ] **Step 4: 增加样式**

```css
  .btn-danger {
    background: #dc2626;
    border-color: #dc2626;
    color: #fff;
  }

  .btn-danger:hover:not(:disabled) {
    background: #b91c1c;
    border-color: #b91c1c;
  }

  .danger-text {
    color: #dc2626;
  }

  .danger-note {
    color: #b91c1c;
    line-height: 1.6;
  }

  .danger-note code {
    overflow-wrap: anywhere;
  }

  .compact-actions {
    display: flex;
    gap: 8px;
    justify-content: flex-end;
  }
```

- [ ] **Step 5: 运行检查与构建**

Run: `npm run check && npm run build`

Expected: 全部通过。

- [ ] **Step 6: 提交**

```bash
git add client/src/routes/+page.svelte
git commit -m "feat(client): add uninstall actions and confirmation"
```

---

### Task 6: 文档、全量检查与手工验证

**Files:**
- Modify: `docs/详细设计说明书.md`
- Modify: `docs/验收清单.md`

- [ ] **Step 1: 更新设计文档**

- 5.3 扫描字段补充 `UninstallString`、`local_id`。
- 5.8 UI 补充每行“卸载”、确认弹窗、注册表/便携版差异。
- 5.9 错误码表增加 `E_UNINSTALL_*`。
- 安全章节补充便携版回收站和路径拒绝规则。

- [ ] **Step 2: 更新验收清单**

在“下载与安装”或新增“卸载”章节增加：
- 注册表应用点击卸载 → 启动官方卸载器；取消 UAC 后应用仍在列表。
- 便携版点击卸载 → 确认后目录和桌面快捷方式进入回收站。
- 没有 `UninstallString` 的注册表应用不显示卸载按钮。
- 便携版目录命中安全规则时不执行，显示阻止原因。

- [ ] **Step 3: 全量检查**

Run: `cargo fmt --check && cargo clippy -q --all-targets -- -D warnings && cargo test`

Workdir: `client/src-tauri`

Run: `npm run check && npm run build`

Workdir: `client`

Run: `server\.venv\Scripts\python -m pytest -q -m "not integration"`

Run: `server\.venv\Scripts\python -m ruff check app tests ..\scripts && server\.venv\Scripts\python -m ruff format --check app tests ..\scripts`

Expected: 全部通过。

- [ ] **Step 4: 手工验证便携版卸载**

1. 创建临时目录 `%TEMP%\winapp-uninstall-test\App`，放入任意 exe。
2. 在桌面创建指向该 exe 的快捷方式。
3. 重新扫描，点击便携版行的“卸载”，确认后检查：
   - 目录已进入回收站；
   - 桌面快捷方式已进入回收站；
   - 应用从列表消失（复扫后）。
4. 清理测试残留。

Expected: 仅删除临时目录和快捷方式，回收站可恢复。

- [ ] **Step 5: 提交**

```bash
git add docs/详细设计说明书.md docs/验收清单.md
git commit -m "docs: document uninstall behavior and safety"
```
