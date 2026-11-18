# winapp-updater — Plan 3: Windows Client (M3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现 Windows 客户端：扫描（注册表 + 桌面快捷方式）→ 匹配签名目录 → 版本比较 → 展示分组 → 按官方来源下载、SHA-256/数字签名校验 → 交互式安装 → 复扫。

**Architecture:** Tauri 2 壳 + Svelte/TS UI；Rust 核心按单一职责拆分（scan/match/version/catalog/download/install/state/orchestrate），纯逻辑模块全部可单测；系统交互（快捷方式、版本资源、Authenticode）通过一次批量 PowerShell 调用完成，避免 COM/FFI 复杂度；下载走 reqwest + 手动重定向校验。

**Tech Stack:** Tauri 2、Rust 2021、Svelte 5 + TypeScript + Vite、reqwest(rustls)、ed25519-dalek、sha2、winreg、tiny_http（测试）。

**Spec:** `docs/详细设计说明书.md` 第 4、5、7 节

## Global Constraints

（逐条适用）Windows 10 1809+/11 x64；目录 `schema_version=1`、`sha256_prefix2`、256 分片；Ed25519 + 规范化 JSON，按 `key_id` 白名单校验；仅 HTTPS 下载、host 白名单（含子域）、≤5 跳重定向逐跳校验、拒绝 IP 字面量/私网/环回/元数据；校验链 size → SHA-256 → Authenticode，`signature_required` 默认 true，失败即删除且无绕过；仅交互式安装（无静默参数），安装后复扫；`consecutive_hits>=2` 才由服务端发布，客户端只消费；版本只升不降，不可比较不判更新；自动拉目录 ≤1 次/24h（打开时检查）；下载并发默认 2；默认零遥测（`opt_in_report=false`）；不做 Store/托盘/静默/自更新/zip；标识 `com.winappupdater.desktop`；UI zh-CN。

---

### Task 1: 依赖、核心类型、错误与原子化状态

**Files:**
- Modify: `client/src-tauri/Cargo.toml`
- Create: `client/src-tauri/src/types.rs`
- Create: `client/src-tauri/src/error.rs`
- Create: `client/src-tauri/src/state.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/tests/state_test.rs`

**Interfaces:**
- Consumes: 无。
- Produces:
  - `types::{LocalApp, Source, CatalogIndex, CatalogShard, CatalogEntry, MatchInfo, Latest, DownloadInfo, Signature, KeyEntry, Catalog}`
  - `error::{AppError, ScanError, CatalogError, DownloadError, InstallError}`
  - `state::{Settings, load_settings, save_settings, data_dir}`
  - `AppError { code: &'static str, message: String }`（`Serialize`，供 IPC 返回）

- [ ] **Step 1: 加依赖**

在 `client/src-tauri/Cargo.toml` 的 `[dependencies]` 增加：

```toml
serde = { version = "1", features = ["derive"] }
serde_json = "1"
thiserror = "2"
sha2 = "0.10"
hex = "0.4"
base64 = "0.22"
ed25519-dalek = "2"
reqwest = { version = "0.12", default-features = false, features = ["rustls-tls", "json", "stream"] }
tokio = { version = "1", features = ["rt-multi-thread", "macros", "time", "fs", "sync"] }
url = "2"
winreg = "0.55"
tempfile = "3"
tracing = "0.1"
tracing-subscriber = { version = "0.3", features = ["env-filter"] }
tracing-appender = "0.2"
futures-util = "0.3"
open = "5"
```

`[dev-dependencies]`：

```toml
tiny_http = "0.12"
```

Run（workdir `client/src-tauri`）：`cargo fetch`
Expected: 依赖解析成功（若某个版本约束与现有 Tauri 冲突，改用能解析的最高兼容版本，不改 API）

- [ ] **Step 2: 写失败测试**

`client/src-tauri/tests/state_test.rs`：

```rust
use std::path::PathBuf;

use winapp_updater_lib::state::{load_settings, save_settings, Settings};

#[test]
fn default_settings_match_spec() {
    let s = Settings::default();
    assert_eq!(s.schema_version, 1);
    assert!(s.auto_check_on_start);
    assert!(s.require_signature);
    assert_eq!(s.download_concurrency, 2);
    assert!(!s.opt_in_report);
    assert!(s.skip_versions.is_empty());
}

#[test]
fn settings_roundtrip_is_atomic() {
    let dir = tempfile::tempdir().unwrap();
    let mut s = load_settings(dir.path());
    s.catalog_url = "https://example.com/current/index.json".into();
    s.skip_versions.insert("google/chrome".into(), vec!["131.0".into()]);
    save_settings(dir.path(), &s).unwrap();
    let loaded = load_settings(dir.path());
    assert_eq!(loaded.catalog_url, s.catalog_url);
    assert_eq!(loaded.skip_versions["google/chrome"], vec!["131.0"]);
    assert!(!PathBuf::from(dir.path()).join("settings.json.tmp").exists());
    assert!(dir.path().join("settings.json").exists());
}
```

> 库名以 `Cargo.toml` 中 `[lib] name` 为准；Tauri 模板默认 `winapp_updater_lib` 或 `app_lib`，测试里改成实际值。

- [ ] **Step 3: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test state_test`
Expected: FAIL（模块不存在）

- [ ] **Step 4: 实现**

`client/src-tauri/src/types.rs`：

```rust
use serde::{Deserialize, Serialize};
use std::path::PathBuf;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Source {
    Registry,
    Shortcut,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LocalApp {
    pub name: String,
    pub version: Option<String>,
    pub publisher: Option<String>,
    pub product_name: Option<String>,
    pub exe_path: Option<PathBuf>,
    pub source: Source,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Signature {
    pub alg: String,
    pub key_id: String,
    pub value: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct KeyEntry {
    pub key_id: String,
    pub public_key_b64: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Stats {
    pub apps: u64,
    pub updatable: u64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Sharding {
    pub algo: String,
    pub count: u32,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CatalogIndex {
    pub schema_version: u32,
    pub generated_at: String,
    pub sharding: Sharding,
    pub stats: Stats,
    pub shards: Vec<String>,
    pub signature: Signature,
}

#[derive(Debug, Clone, Deserialize)]
pub struct MatchInfo {
    pub publisher_names: Vec<String>,
    pub product_names: Vec<String>,
    #[serde(default)]
    pub exe_names: Vec<String>,
    #[serde(default)]
    pub signer_subjects: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Latest {
    pub version: Option<String>,
    pub release_date: Option<String>,
    pub confidence: f64,
    pub source_url: String,
    pub verified_at: String,
    pub consecutive_hits: u32,
}

#[derive(Debug, Clone, Deserialize)]
pub struct DownloadInfo {
    #[serde(rename = "type")]
    pub kind: String,
    pub url: Option<String>,
    pub arch: Option<String>,
    #[serde(rename = "kind")]
    pub file_kind: Option<String>,
    pub size: Option<u64>,
    pub sha256: Option<String>,
    pub signature_required: bool,
    pub install_args: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CatalogEntry {
    pub key: String,
    pub display_name: String,
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(rename = "match")]
    pub match_info: MatchInfo,
    pub official_site: String,
    pub download_page: String,
    pub latest: Latest,
    pub download: DownloadInfo,
    pub allowed_hosts: Vec<String>,
    pub fallback_url: String,
    pub status: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CatalogShard {
    pub schema_version: u32,
    pub generated_at: String,
    pub apps: Vec<CatalogEntry>,
    pub signature: Signature,
}

#[derive(Debug, Clone)]
pub struct Catalog {
    pub index: CatalogIndex,
    pub entries: Vec<CatalogEntry>,
}
```

> 注意 JSON 字段名是 `download.kind`（表示 exe/msi）而 `download.type` 表示 direct/landing；Rust 里分别命名为 `file_kind`/`kind`，务必与上表 `serde(rename)` 保持一致。

`client/src-tauri/src/error.rs`：

```rust
use serde::Serialize;

#[derive(Debug, Serialize)]
pub struct AppError {
    pub code: String,
    pub message: String,
}

impl AppError {
    pub fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self { code: code.to_string(), message: message.into() }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum ScanError {
    #[error("registry read failed: {0}")]
    Registry(String),
    #[error("shortcut scan failed: {0}")]
    Shortcut(String),
}

#[derive(Debug, thiserror::Error)]
pub enum CatalogError {
    #[error("network error: {0}")]
    Network(String),
    #[error("signature verification failed")]
    Signature,
    #[error("unsupported catalog schema: {0}")]
    Schema(String),
    #[error("catalog rolled back: {0} < {1}")]
    Rollback(String, String),
    #[error("cache missing")]
    CacheMiss,
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}

#[derive(Debug, thiserror::Error)]
pub enum DownloadError {
    #[error("network error: {0}")]
    Network(String),
    #[error("host not allowed: {0}")]
    Host(String),
    #[error("too many redirects")]
    Redirects,
    #[error("size mismatch: expected {expected}, got {actual}")]
    Size { expected: u64, actual: u64 },
    #[error("sha256 mismatch")]
    Hash,
    #[error("cancelled")]
    Cancelled,
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}

#[derive(Debug, thiserror::Error)]
pub enum InstallError {
    #[error("launch failed: {0}")]
    Launch(String),
}

#[derive(Debug, thiserror::Error)]
pub enum VerifyError {
    #[error("signature check failed: {0}")]
    Command(String),
}
```

`client/src-tauri/src/state.rs`：

```rust
use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tempfile::NamedTempFile;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Settings {
    pub schema_version: u32,
    pub catalog_url: String,
    pub auto_check_on_start: bool,
    pub require_signature: bool,
    pub download_concurrency: u32,
    pub skip_versions: BTreeMap<String, Vec<String>>,
    pub opt_in_report: bool,
    pub last_check_at: Option<String>,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            schema_version: 1,
            catalog_url: "https://example.com/winapp-updater/current/index.json".into(),
            auto_check_on_start: true,
            require_signature: true,
            download_concurrency: 2,
            skip_versions: BTreeMap::new(),
            opt_in_report: false,
            last_check_at: None,
        }
    }
}

pub fn data_dir() -> PathBuf {
    dirs::data_local_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join("winapp-updater")
}

pub fn load_settings(dir: &Path) -> Settings {
    let path = dir.join("settings.json");
    fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

pub fn save_json<T: Serialize>(dir: &Path, name: &str, value: &T) -> io::Result<()> {
    fs::create_dir_all(dir)?;
    let mut tmp = NamedTempFile::new_in(dir)?;
    serde_json::to_writer_pretty(tmp.as_file_mut(), value)
        .map_err(|e| io::Error::new(io::ErrorKind::Other, e))?;
    tmp.as_file_mut().sync_all()?;
    tmp.persist(dir.join(name)).map_err(|e| e.error)?;
    Ok(())
}

pub fn save_settings(dir: &Path, settings: &Settings) -> io::Result<()> {
    save_json(dir, "settings.json", settings)
}
```

`dirs` 未在依赖里：在 `Cargo.toml` 增加 `dirs = "5"`。

在 `client/src-tauri/src/lib.rs` 顶部注册：

```rust
pub mod error;
pub mod state;
pub mod types;
```

- [ ] **Step 5: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test state_test`
Expected: 2 passed

- [ ] **Step 6: Commit**

```bash
git add client/src-tauri/Cargo.toml client/src-tauri/src client/src-tauri/tests && git commit -m "feat(client): core types, errors, atomic settings storage"
```

---

### Task 2: 版本解析与比较

**Files:**
- Create: `client/src-tauri/src/version.rs`
- Modify: `client/src-tauri/src/lib.rs`（`pub mod version;`）
- Create: `client/src-tauri/tests/version_test.rs`

**Interfaces:**
- Produces: `Version { nums: Vec<u64>, prerelease: bool, raw: String }`、`parse(&str) -> Option<Version>`、`compare(&Version, &Version) -> Ordering`、`compare_str(&str, &str) -> Option<Ordering>`。

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/version_test.rs`：

```rust
use std::cmp::Ordering;

use winapp_updater_lib::version::{compare_str, parse};

#[test]
fn compares_numeric_segments() {
    assert_eq!(compare_str("1.2.3", "1.2.10"), Some(Ordering::Less));
    assert_eq!(compare_str("v2.1", "2.1.0"), Some(Ordering::Equal));
    assert_eq!(compare_str("2024.10", "2024.9"), Some(Ordering::Greater));
    assert_eq!(compare_str("11.0.1 build 123", "11.0.1"), Some(Ordering::Equal));
}

#[test]
fn prerelease_is_lower_than_release() {
    assert_eq!(compare_str("1.0 beta", "1.0"), Some(Ordering::Less));
    assert_eq!(compare_str("2.0-rc1", "2.0"), Some(Ordering::Less));
    assert_eq!(compare_str("2.0", "2.0"), Some(Ordering::Equal));
}

#[test]
fn unparseable_returns_none() {
    assert!(parse("unknown").is_none());
    assert_eq!(compare_str("unknown", "1.0"), None);
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test version_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`client/src-tauri/src/version.rs`：

```rust
use std::cmp::Ordering;

#[derive(Debug, Clone, PartialEq)]
pub struct Version {
    pub nums: Vec<u64>,
    pub prerelease: bool,
    pub raw: String,
}

fn split_groups(raw: &str) -> Vec<Vec<u64>> {
    let mut groups: Vec<Vec<u64>> = Vec::new();
    let mut current: Vec<u64> = Vec::new();
    let mut chars = raw.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch.is_ascii_digit() {
            let mut value = ch.to_digit(10).unwrap() as u64;
            while let Some(&next) = chars.peek() {
                if next.is_ascii_digit() {
                    value = value * 10 + next.to_digit(10).unwrap() as u64;
                    chars.next();
                } else {
                    break;
                }
            }
            current.push(value);
        } else if "._-".contains(ch) && !current.is_empty() {
            let followed_by_digit = matches!(chars.peek(), Some(d) if d.is_ascii_digit());
            if !followed_by_digit {
                groups.push(std::mem::take(&mut current));
            }
        } else if !current.is_empty() {
            groups.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        groups.push(current);
    }
    groups
}

pub fn parse(raw: &str) -> Option<Version> {
    let groups = split_groups(raw);
    let best = groups
        .into_iter()
        .max_by_key(|g| (g.len(), g.iter().copied().max().unwrap_or(0)))?;
    if best.is_empty() {
        return None;
    }
    let lower = raw.to_lowercase();
    let prerelease = ["alpha", "beta", "rc", "pre", "dev", "预览"]
        .iter()
        .any(|token| lower.contains(token));
    Some(Version { nums: best, prerelease, raw: raw.to_string() })
}

pub fn compare(a: &Version, b: &Version) -> Ordering {
    let width = a.nums.len().max(b.nums.len());
    let mut left = a.nums.clone();
    let mut right = b.nums.clone();
    left.resize(width, 0);
    right.resize(width, 0);
    match left.cmp(&right) {
        Ordering::Equal => match (a.prerelease, b.prerelease) {
            (true, false) => Ordering::Less,
            (false, true) => Ordering::Greater,
            _ => Ordering::Equal,
        },
        other => other,
    }
}

pub fn compare_str(a: &str, b: &str) -> Option<Ordering> {
    Some(compare(&parse(a)?, &parse(b)?))
}
```

- [ ] **Step 4: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test version_test`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/version.rs client/src-tauri/src/lib.rs client/src-tauri/tests/version_test.rs && git commit -m "feat(client): version parsing and comparison"
```

---

### Task 3: 名称归一化与应用匹配

**Files:**
- Create: `client/src-tauri/src/matcher.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/tests/matcher_test.rs`

**Interfaces:**
- Produces: `normalize(&str) -> String`、`Confidence {High,Medium,Low}`、`MatchResult<'a>{entry:&'a CatalogEntry, confidence:Confidence}`、`match_app<'a>(&LocalApp, &'a [CatalogEntry]) -> Option<MatchResult<'a>>`。

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/matcher_test.rs`：

```rust
use std::path::PathBuf;

use winapp_updater_lib::matcher::{match_app, normalize, Confidence};
use winapp_updater_lib::types::*;

fn entry(key: &str, publishers: &[&str], products: &[&str], exes: &[&str], aliases: &[&str]) -> CatalogEntry {
    CatalogEntry {
        key: key.into(),
        display_name: products[0].into(),
        aliases: aliases.iter().map(|s| s.to_string()).collect(),
        match_info: MatchInfo {
            publisher_names: publishers.iter().map(|s| s.to_string()).collect(),
            product_names: products.iter().map(|s| s.to_string()).collect(),
            exe_names: exes.iter().map(|s| s.to_string()).collect(),
            signer_subjects: vec![],
        },
        official_site: "https://example.com/".into(),
        download_page: "https://example.com/".into(),
        latest: Latest {
            version: Some("1.0".into()), release_date: None, confidence: 1.0,
            source_url: "https://example.com/".into(), verified_at: "2026-11-18T00:00:00Z".into(),
            consecutive_hits: 2,
        },
        download: DownloadInfo {
            kind: "landing".into(), url: None, arch: None, file_kind: None,
            size: None, sha256: None, signature_required: true, install_args: None,
        },
        allowed_hosts: vec!["example.com".into()],
        fallback_url: "https://example.com/".into(),
        status: "landing".into(),
        updated_at: "2026-11-18T00:00:00Z".into(),
    }
}

fn app(name: &str, publisher: &str, product: &str, exe: &str) -> LocalApp {
    LocalApp {
        name: name.into(),
        version: Some("1.0".into()),
        publisher: Some(publisher.into()),
        product_name: Some(product.into()),
        exe_path: Some(PathBuf::from(format!(r"C:\Program Files\App\{exe}"))),
        source: Source::Registry,
    }
}

#[test]
fn normalization_strips_noise() {
    assert_eq!(normalize("Google Chrome (x64)"), normalize("google  chrome"));
    assert_eq!(normalize("WPS Office 正式版"), normalize("wps office"));
    assert_eq!(normalize("腾讯QQ 客户端"), normalize("腾讯qq"));
}

#[test]
fn matches_by_publisher_and_product_case_insensitive() {
    let entries = vec![entry("google/chrome", &["Google LLC"], &["Google Chrome"], &["chrome.exe"], &["Chrome", "谷歌浏览器"])];
    let local = app("Google Chrome", "Google Inc.", "Google Chrome", "chrome.exe");
    let result = match_app(&local, &entries).unwrap();
    assert_eq!(result.confidence, Confidence::High);
}

#[test]
fn matches_chinese_alias_with_same_publisher() {
    let entries = vec![entry("tencent/wechat", &["Tencent"], &["WeChat"], &["WeChat.exe"], &["微信"])];
    let local = app("微信", "Tencent", "WeChat", "WeChat.exe");
    assert!(match_app(&local, &entries).is_some());
}

#[test]
fn rejects_when_publisher_differs() {
    let entries = vec![entry("google/chrome", &["Google LLC"], &["Google Chrome"], &["chrome.exe"], &[])];
    let local = app("Google Chrome", "Evil Corp", "Google Chrome", "chrome.exe");
    assert!(match_app(&local, &entries).is_none());
}

#[test]
fn low_confidence_fuzzy_match_requires_same_publisher() {
    let entries = vec![entry("foo/editor", &["Foo Inc."], &["Foo Editor Pro"], &[], &[])];
    let local = app("Foo Editor Pro X", "Foo LLC", "Foo Editor Pro X", "foo.exe");
    let result = match_app(&local, &entries).unwrap();
    assert_eq!(result.confidence, Confidence::Low);
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test matcher_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`client/src-tauri/src/matcher.rs`：

```rust
use crate::types::{CatalogEntry, LocalApp};

const REMOVED_TOKENS: &[&str] = &[
    "inc", "llc", "ltd", "corp", "corporation", "co", "gmbh", "limited",
    "setup", "client", "official", "正式版", "客户端", "有限公司", "股份有限公司",
];

pub fn normalize(raw: &str) -> String {
    let mut stripped = String::new();
    let mut depth = 0i32;
    for ch in raw.chars() {
        match ch {
            '(' | '（' | '[' | '【' => depth += 1,
            ')' | '）' | ']' | '】' => depth = (depth - 1).max(0),
            _ if depth == 0 => stripped.push(ch),
            _ => {}
        }
    }
    let cleaned: String = stripped
        .to_lowercase()
        .chars()
        .map(|ch| if ch.is_alphanumeric() { ch } else { ' ' })
        .collect();
    let mut kept: Vec<String> = Vec::new();
    for token in cleaned.split_whitespace() {
        if REMOVED_TOKENS.contains(&token) {
            continue;
        }
        if token.chars().any(|c| c.is_ascii_digit()) {
            continue;
        }
        kept.push(token.to_string());
    }
    kept.join("")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Confidence {
    High,
    Medium,
    Low,
}

#[derive(Debug, Clone)]
pub struct MatchResult<'a> {
    pub entry: &'a CatalogEntry,
    pub confidence: Confidence,
}

fn levenshtein(a: &str, b: &str) -> usize {
    let a: Vec<char> = a.chars().collect();
    let b: Vec<char> = b.chars().collect();
    let mut prev: Vec<usize> = (0..=b.len()).collect();
    let mut cur = vec![0usize; b.len() + 1];
    for i in 1..=a.len() {
        cur[0] = i;
        for j in 1..=b.len() {
            let cost = if a[i - 1] == b[j - 1] { 0 } else { 1 };
            cur[j] = (prev[j] + 1).min(cur[j - 1] + 1).min(prev[j - 1] + cost);
        }
        std::mem::swap(&mut prev, &mut cur);
    }
    prev[b.len()]
}

fn similarity(a: &str, b: &str) -> f64 {
    if a.is_empty() && b.is_empty() {
        return 1.0;
    }
    let distance = levenshtein(a, b) as f64;
    1.0 - distance / a.chars().count().max(b.chars().count()) as f64
}

pub fn match_app<'a>(app: &LocalApp, entries: &'a [CatalogEntry]) -> Option<MatchResult<'a>> {
    let publisher = app.publisher.as_deref().map(normalize).unwrap_or_default();
    let name = normalize(&app.name);
    let product = app.product_name.as_deref().map(normalize).unwrap_or_default();
    let exe = app
        .exe_path
        .as_ref()
        .and_then(|p| p.file_name())
        .and_then(|n| n.to_str())
        .map(|s| s.to_lowercase());

    let mut best: Option<MatchResult<'a>> = None;
    for entry in entries {
        for entry_pub in &entry.match_info.publisher_names {
            let publisher_match = !publisher.is_empty() && normalize(entry_pub) == publisher;

            let mut confidence: Option<Confidence> = None;
            for entry_product in &entry.match_info.product_names {
                let normalized_product = normalize(entry_product);
                if publisher_match && (normalized_product == name || normalized_product == product) {
                    confidence = Some(Confidence::High);
                }
            }
            if confidence.is_none() && publisher_match {
                for alias in &entry.aliases {
                    let normalized_alias = normalize(alias);
                    if !normalized_alias.is_empty()
                        && (normalized_alias.contains(&name) || name.contains(&normalized_alias))
                    {
                        confidence = Some(Confidence::High);
                    }
                }
            }
            if confidence.is_none() && publisher_match {
                if let Some(exe_name) = &exe {
                    if entry.match_info.exe_names.iter().any(|e| e.to_lowercase() == *exe_name) {
                        confidence = Some(Confidence::Medium);
                    }
                }
            }
            if confidence.is_none() && publisher_match {
                let candidates = std::iter::once(name.clone())
                    .chain(std::iter::once(product.clone()))
                    .filter(|s| !s.is_empty());
                for candidate in candidates {
                    let hit = entry
                        .match_info
                        .product_names
                        .iter()
                        .map(|p| normalize(p))
                        .chain(entry.aliases.iter().map(|a| normalize(a)))
                        .any(|catalog_name| similarity(&candidate, &catalog_name) >= 0.85);
                    if hit {
                        confidence = Some(Confidence::Low);
                    }
                }
            }
            if let Some(level) = confidence {
                let better = match &best {
                    None => true,
                    Some(current) => match (level, current.confidence) {
                        (Confidence::High, Confidence::High) => false,
                        (Confidence::High, _) => true,
                        (Confidence::Medium, Confidence::Low) => true,
                        _ => false,
                    },
                };
                if better {
                    best = Some(MatchResult { entry, confidence: level });
                }
            }
        }
    }
    best
}
```

- [ ] **Step 4: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test matcher_test`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/matcher.rs client/src-tauri/src/lib.rs client/src-tauri/tests/matcher_test.rs && git commit -m "feat(client): name normalization and catalog matching"
```

---

### Task 4: 注册表扫描与系统自带过滤

**Files:**
- Create: `client/src-tauri/src/scan/mod.rs`
- Create: `client/src-tauri/src/scan/registry.rs`
- Create: `client/src-tauri/src/scan/filter.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/tests/registry_test.rs`

**Interfaces:**
- Produces: `RawKey { path:String, values:BTreeMap<String,String> }`、`build_apps(Vec<RawKey>) -> (Vec<LocalApp>, usize)`、`scan_registry() -> Result<Vec<RawKey>, ScanError>`。

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/registry_test.rs`：

```rust
use std::collections::BTreeMap;

use winapp_updater_lib::scan::registry::{build_apps, RawKey};

fn key(name: &str, pairs: &[(&str, &str)]) -> RawKey {
    RawKey {
        path: format!(r"HKLM\...\{name}"),
        values: pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect::<BTreeMap<_, _>>(),
    }
}

#[test]
fn builds_app_from_display_values() {
    let raw = vec![key("Chrome", &[
        ("DisplayName", "Google Chrome"),
        ("DisplayVersion", "131.0.6778.86"),
        ("Publisher", "Google LLC"),
        ("DisplayIcon", r#""C:\Program Files\Google\Chrome\Application\chrome.exe",0"#),
    ])];
    let (apps, filtered) = build_apps(raw);
    assert_eq!(filtered, 0);
    assert_eq!(apps.len(), 1);
    assert_eq!(apps[0].name, "Google Chrome");
    assert_eq!(apps[0].version.as_deref(), Some("131.0.6778.86"));
    assert_eq!(apps[0].exe_path.as_deref().unwrap().file_name().unwrap(), "chrome.exe");
}

#[test]
fn filters_updates_and_system_components() {
    let raw = vec![
        key("KB1", &[("DisplayName", "Security Update for Windows (KB5031234)"), ("ReleaseType", "Security Update")]),
        key("VC", &[("DisplayName", "Microsoft Visual C++ 2015-2022 Redistributable"), ("Publisher", "Microsoft Corporation"), ("InstallLocation", r"C:\Program Files\Microsoft Visual Studio")]),
        key("Sys", &[("DisplayName", "Microsoft Edge Update"), ("SystemComponent", "1")]),
        key("NoName", &[("DisplayVersion", "1.0")]),
        key("Real", &[("DisplayName", "Real App"), ("DisplayVersion", "2.0"), ("Publisher", "Real Inc.")]),
    ];
    let (apps, filtered) = build_apps(raw);
    assert_eq!(apps.len(), 1);
    assert_eq!(apps[0].name, "Real App");
    assert_eq!(filtered, 4);
}

#[test]
fn dedupes_by_executable_case_insensitively() {
    let raw = vec![
        key("A", &[("DisplayName", "App"), ("DisplayVersion", "1.0"), ("DisplayIcon", r"C:\App\App.exe")]),
        key("B", &[("DisplayName", "App"), ("DisplayVersion", "1.0"), ("DisplayIcon", r"c:\app\app.exe,0")]),
    ];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test registry_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`client/src-tauri/src/scan/mod.rs`：

```rust
pub mod filter;
pub mod registry;
```

`client/src-tauri/src/scan/registry.rs`：

```rust
use std::collections::{BTreeMap, HashSet};
use std::path::PathBuf;

use crate::error::ScanError;
use crate::types::{LocalApp, Source};

pub const UNINSTALL_PATHS: &[&str] = &[
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
];

#[derive(Debug, Clone)]
pub struct RawKey {
    pub path: String,
    pub values: BTreeMap<String, String>,
}

pub fn clean_icon_path(raw: &str) -> Option<PathBuf> {
    let trimmed = raw.trim().trim_matches('"');
    let without_index = trimmed.rsplit_once(',')
        .filter(|(_, idx)| idx.trim().parse::<i32>().is_ok())
        .map(|(path, _)| path)
        .unwrap_or(trimmed);
    let cleaned = without_index.trim().trim_matches('"');
    if cleaned.is_empty() { None } else { Some(PathBuf::from(cleaned)) }
}

pub fn build_apps(keys: Vec<RawKey>) -> (Vec<LocalApp>, usize) {
    let mut apps = Vec::new();
    let mut filtered = 0;
    let mut seen_exes: HashSet<String> = HashSet::new();
    for raw in keys {
        match crate::scan::filter::filter_key(&raw.values) {
            Some(_) => {
                filtered += 1;
                continue;
            }
            None => {}
        }
        let name = raw.values.get("DisplayName").cloned().unwrap_or_default();
        let exe_path = raw
            .values
            .get("DisplayIcon")
            .and_then(|v| clean_icon_path(v))
            .or_else(|| raw.values.get("InstallLocation").map(PathBuf::from));
        if let Some(path) = &exe_path {
            let normalized = path.to_string_lossy().to_lowercase();
            if !seen_exes.insert(normalized) {
                continue;
            }
        }
        apps.push(LocalApp {
            name,
            version: raw.values.get("DisplayVersion").cloned(),
            publisher: raw.values.get("Publisher").cloned(),
            product_name: None,
            exe_path,
            source: Source::Registry,
        });
    }
    (apps, filtered)
}

#[cfg(windows)]
pub fn scan_registry() -> Result<Vec<RawKey>, ScanError> {
    use winreg::enums::{HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ};
    use winreg::RegKey;

    let mut keys = Vec::new();
    let hives = [
        (HKEY_LOCAL_MACHINE, "HKLM"),
        (HKEY_CURRENT_USER, "HKCU"),
    ];
    for (hive, label) in hives {
        for path in UNINSTALL_PATHS {
            let root = RegKey::predef(hive);
            let Ok(uninstall) = root.open_subkey_with_flags(path, KEY_READ) else { continue; };
            for sub in uninstall.enum_keys().flatten() {
                let Ok(key) = uninstall.open_subkey_with_flags(&sub, KEY_READ) else { continue; };
                let mut values = BTreeMap::new();
                for (value_name, _) in key.enum_values().flatten() {
                    if let Ok(value) = key.get_value::<String, _>(&value_name) {
                        values.insert(value_name, value);
                    }
                }
                keys.push(RawKey { path: format!(r"{label}\{path}\{sub}"), values });
            }
        }
    }
    Ok(keys)
}

#[cfg(not(windows))]
pub fn scan_registry() -> Result<Vec<RawKey>, ScanError> {
    Err(ScanError::Registry("windows only".into()))
}
```

> `enum_keys()` 在 32 位视图下会漏掉 64 位项；如需双视图，使用 `KEY_WOW64_64KEY`/`KEY_WOW64_32KEY` 各读一次并在测试中覆盖（MVP 用默认视图，安装包多为 64 位）。

`client/src-tauri/src/scan/filter.rs`：

```rust
use std::collections::BTreeMap;

const SYSTEM_PUBLISHERS: &[&str] = &["microsoft", "microsoft corporation", "windows", "oem"];
const BUILTIN_NAMES: &[&str] = &[
    "microsoft visual c++", ".net framework", "windows sdk", "windows software development kit",
    "microsoft edge update", "microsoft edge webview2 runtime", "windows driver package",
];

pub fn is_kb_name(name: &str) -> bool {
    let upper = name.to_uppercase();
    upper.starts_with("KB") && upper[2..].chars().all(|c| c.is_ascii_digit()) && upper.len() >= 8
}

fn publisher_is_system(value: &str) -> bool {
    let lower = value.trim().to_lowercase();
    SYSTEM_PUBLISHERS.contains(&lower.as_str())
}

fn path_is_system(value: &str) -> bool {
    let lower = value.to_lowercase();
    lower.contains(r"\windows\")
        || lower.contains(r"\windowsapps")
        || lower.contains(r"\common files")
}

pub fn filter_key(values: &BTreeMap<String, String>) -> Option<&'static str> {
    if values.get("SystemComponent").map(|v| v == "1").unwrap_or(false) {
        return Some("system_component");
    }
    if values.get("ParentKeyName").is_some() {
        return Some("parent_key");
    }
    if let Some(release) = values.get("ReleaseType") {
        let lower = release.to_lowercase();
        if ["update", "hotfix", "security update", "servicepack"].iter().any(|r| lower.contains(r)) {
            return Some("release_type");
        }
    }
    let name = values.get("DisplayName").map(|s| s.as_str()).unwrap_or("");
    if name.is_empty() {
        return Some("missing_name");
    }
    if is_kb_name(name) {
        return Some("kb_update");
    }
    let lower_name = name.to_lowercase();
    if BUILTIN_NAMES.iter().any(|n| lower_name.contains(n)) {
        return Some("builtin_name");
    }
    let publisher = values.get("Publisher").map(|s| s.as_str()).unwrap_or("");
    if publisher_is_system(publisher) {
        let path = values
            .get("InstallLocation")
            .map(|s| s.as_str())
            .or_else(|| values.get("DisplayIcon").map(|s| s.as_str()))
            .unwrap_or("");
        if path.is_empty() || path_is_system(path) {
            return Some("microsoft_system");
        }
    }
    None
}
```

- [ ] **Step 4: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test registry_test`
Expected: 3 passed
Run（workdir `client/src-tauri`）：`cargo test --lib`（Windows 上可加一个 `#[test] fn scan_does_not_panic(){ let _ = scan_registry(); }`）
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/scan client/src-tauri/src/lib.rs client/src-tauri/tests/registry_test.rs && git commit -m "feat(client): registry scan with system component filtering and dedupe"
```

---

### Task 5: 桌面快捷方式 + PE 版本信息（PowerShell 批量）

**Files:**
- Create: `client/src-tauri/src/scan/shortcuts.rs`
- Modify: `client/src-tauri/src/scan/mod.rs`
- Create: `client/src-tauri/tests/shortcuts_test.rs`

**Interfaces:**
- Produces: `ShortcutInfo { name, target, company, product, file_version }`、`parse_shortcuts_json(&str) -> Vec<ShortcutInfo>`、`build_portable_apps(Vec<ShortcutInfo>, &HashSet<String>) -> (Vec<LocalApp>, usize)`、`scan_desktop_shortcuts() -> Result<Vec<ShortcutInfo>, ScanError>`。

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/shortcuts_test.rs`：

```rust
use std::collections::HashSet;

use winapp_updater_lib::scan::shortcuts::{build_portable_apps, parse_shortcuts_json};

#[test]
fn parses_single_object_and_array() {
    let array = r#"[{"name":"Demo","target":"C:\\Demo\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}]"#;
    let one = r#"{"name":"Demo","target":"C:\\Demo\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}"#;
    assert_eq!(parse_shortcuts_json(array).len(), 1);
    assert_eq!(parse_shortcuts_json(one).len(), 1);
    assert!(parse_shortcuts_json("").is_empty());
}

#[test]
fn builds_portable_app_and_dedupes() {
    let info = parse_shortcuts_json(
        r#"[{"name":"Demo","target":"C:\\Demo\\demo.exe","company":"Demo Inc.","product":"Demo Pro","file_version":"1.2.3"}]"#,
    );
    let mut seen = HashSet::new();
    seen.insert(r"c:\demo\demo.exe".to_string());
    let (apps, skipped) = build_portable_apps(info, &seen);
    assert!(apps.is_empty());
    assert_eq!(skipped, 1);
}

#[test]
fn skips_microsoft_and_missing_version() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"Edge","target":"C:\\Program Files\\Edge\\msedge.exe","company":"Microsoft Corporation","product":"Edge","file_version":"120.0"},
          {"name":"NoVer","target":"C:\\Tools\\nov.exe","company":"Tools Inc.","product":"NoVer","file_version":null}
        ]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new());
    assert!(apps.is_empty());
    assert_eq!(skipped, 2);
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test shortcuts_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`client/src-tauri/src/scan/shortcuts.rs`：

```rust
use std::collections::HashSet;
use std::path::PathBuf;

use serde::Deserialize;

use crate::error::ScanError;
use crate::types::{LocalApp, Source};

#[derive(Debug, Clone, Deserialize)]
pub struct ShortcutInfo {
    pub name: String,
    pub target: String,
    #[serde(default)]
    pub company: Option<String>,
    #[serde(default)]
    pub product: Option<String>,
    #[serde(default)]
    pub file_version: Option<String>,
}

pub fn parse_shortcuts_json(raw: &str) -> Vec<ShortcutInfo> {
    let trimmed = raw.trim().trim_start_matches('\u{feff}');
    if trimmed.is_empty() {
        return Vec::new();
    }
    if let Ok(items) = serde_json::from_str::<Vec<ShortcutInfo>>(trimmed) {
        return items;
    }
    serde_json::from_str::<ShortcutInfo>(trimmed).map(|one| vec![one]).unwrap_or_default()
}

pub fn build_portable_apps(
    infos: Vec<ShortcutInfo>,
    seen_exes: &HashSet<String>,
) -> (Vec<LocalApp>, usize) {
    let mut apps = Vec::new();
    let mut skipped = 0;
    for info in infos {
        let company = info.company.clone().unwrap_or_default();
        let version = info.file_version.clone().filter(|v| !v.trim().is_empty());
        if company.is_empty()
            || company.to_lowercase().contains("microsoft")
            || version.is_none()
        {
            skipped += 1;
            continue;
        }
        if seen_exes.contains(&info.target.to_lowercase()) {
            skipped += 1;
            continue;
        }
        apps.push(LocalApp {
            name: info.product.clone().filter(|p| !p.trim().is_empty()).unwrap_or(info.name),
            version,
            publisher: Some(company),
            product_name: info.product,
            exe_path: Some(PathBuf::from(&info.target)),
            source: Source::Shortcut,
        });
    }
    (apps, skipped)
}

const SCRIPT: &str = r#"
$ErrorActionPreference = 'SilentlyContinue'
$shell = New-Object -ComObject WScript.Shell
$dirs = @("$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop")
$items = foreach ($dir in $dirs) {
  if (Test-Path -LiteralPath $dir) {
    Get-ChildItem -LiteralPath $dir -Filter *.lnk | ForEach-Object {
      $target = $shell.CreateShortcut($_.FullName).TargetPath
      if ($target -and (Test-Path -LiteralPath $target)) {
        $vi = (Get-Item -LiteralPath $target).VersionInfo
        [pscustomobject]@{
          name = $_.BaseName
          target = $target
          company = $vi.CompanyName
          product = $vi.ProductName
          file_version = $vi.FileVersion
        }
      }
    }
  }
}
$items | ConvertTo-Json -Compress
"#;

#[cfg(windows)]
pub fn scan_desktop_shortcuts() -> Result<Vec<ShortcutInfo>, ScanError> {
    use std::process::Command;

    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", SCRIPT])
        .output()
        .map_err(|e| ScanError::Shortcut(e.to_string()))?;
    let text = String::from_utf8_lossy(&output.stdout);
    Ok(parse_shortcuts_json(&text))
}

#[cfg(not(windows))]
pub fn scan_desktop_shortcuts() -> Result<Vec<ShortcutInfo>, ScanError> {
    Err(ScanError::Shortcut("windows only".into()))
}
```

- [ ] **Step 4: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test shortcuts_test`
Expected: 3 passed
Run（Windows 手工）：`powershell -NoProfile -Command "$env:USERPROFILE\Desktop"` 确认脚本可运行；随后 `cargo test --lib` 若加了集成调用应不 panic。

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/scan client/src-tauri/tests/shortcuts_test.rs && git commit -m "feat(client): desktop shortcut scan via powershell batch"
```

---

### Task 6: 目录拉取、验签、缓存与防回滚

**Files:**
- Create: `client/src-tauri/src/catalog/mod.rs`
- Create: `client/src-tauri/src/catalog/verify.rs`
- Create: `scripts/gen_client_keyring.py`
- Create: `client/src-tauri/keys.dev.json`（脚本生成）
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/tests/catalog_test.rs`

**Interfaces:**
- Produces:
  - `canonical_bytes(&serde_json::Value) -> Vec<u8>`
  - `load_keyring(&str) -> Result<Vec<KeyEntry>, CatalogError>`、`keyring() -> Vec<KeyEntry>`（内置 `keys.dev.json`）
  - `verify_signed(&Value, &[KeyEntry]) -> Result<(), CatalogError>`
  - `parse_index(&Value) -> Result<CatalogIndex, CatalogError>`、`parse_shard(&Value) -> Result<CatalogShard, CatalogError>`
  - `async fetch_catalog(base_url: &str, keyring: &[KeyEntry], cache_dir: &Path) -> Result<Catalog, CatalogError>`
  - `load_cached(cache_dir: &Path, keyring: &[KeyEntry]) -> Result<Catalog, CatalogError>`

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/catalog_test.rs`：

```rust
use std::collections::HashMap;
use std::io::Cursor;
use std::path::PathBuf;
use std::sync::Arc;

use base64::Engine;
use ed25519_dalek::SigningKey;
use tiny_http::{Header, Response, Server};
use winapp_updater_lib::catalog::{fetch_catalog, load_cached, verify_signed};
use winapp_updater_lib::types::KeyEntry;

fn fixture_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../shared/fixtures/catalog-signed")
}

fn test_keyring() -> Vec<KeyEntry> {
    let key = SigningKey::from_bytes(&[7u8; 32]);
    vec![KeyEntry {
        key_id: "test-2026-11".into(),
        public_key_b64: base64::engine::general_purpose::STANDARD
            .encode(key.verifying_key().to_bytes()),
    }]
}

fn serve(files: HashMap<String, Vec<u8>>) -> String {
    let server = Arc::new(Server::http("127.0.0.1:0").unwrap());
    let port = server.server_addr().to_ip().unwrap().port();
    let files = Arc::new(files);
    let handle = Arc::clone(&server);
    std::thread::spawn(move || {
        for request in handle.incoming_requests() {
            let path = request.url().trim_start_matches('/').to_string();
            match files.get(&path) {
                Some(bytes) => {
                    let header = Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]).unwrap();
                    let _ = request.respond(Response::new(200.into(), vec![header], Cursor::new(bytes.clone()), Some(bytes.len()), None));
                }
                None => { let _ = request.respond(Response::empty(404)); }
            }
        }
    });
    format!("http://127.0.0.1:{port}")
}

#[tokio::test]
async fn fetches_verifies_and_caches_fixture() {
    let dir = fixture_dir();
    let mut files = HashMap::new();
    for entry in std::fs::read_dir(&dir).unwrap().flatten() {
        files.insert(entry.file_name().to_string_lossy().to_string(), std::fs::read(entry.path()).unwrap());
    }
    let base = serve(files);
    let cache = tempfile::tempdir().unwrap();
    let catalog = fetch_catalog(&base, &test_keyring(), cache.path()).await.unwrap();
    assert!(catalog.entries.len() >= 2);
    assert!(catalog.entries.iter().any(|e| e.key == "google/chrome"));
    let cached = load_cached(cache.path(), &test_keyring()).unwrap();
    assert_eq!(cached.entries.len(), catalog.entries.len());
}

#[tokio::test]
async fn rejects_tampered_index() {
    let dir = fixture_dir();
    let mut index: serde_json::Value = serde_json::from_slice(
        &std::fs::read(dir.join("index.json")).unwrap()
    ).unwrap();
    index["stats"]["apps"] = serde_json::json!(999);
    let mut files = HashMap::new();
    files.insert("index.json".to_string(), serde_json::to_vec(&index).unwrap());
    let base = serve(files);
    let cache = tempfile::tempdir().unwrap();
    let err = fetch_catalog(&base, &test_keyring(), cache.path()).await.unwrap_err();
    assert!(matches!(err, winapp_updater_lib::error::CatalogError::Signature));
}

#[test]
fn verify_rejects_unknown_key_id() {
    let doc: serde_json::Value = serde_json::from_slice(
        &std::fs::read(fixture_dir().join("index.json")).unwrap()
    ).unwrap();
    assert!(verify_signed(&doc, &[]).is_err());
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test catalog_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 生成内置测试公钥**

`scripts/gen_client_keyring.py`：

```python
from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.sign import derive_test_key  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-file", help="base64 public key file (production)")
    parser.add_argument("--key-id", default="test-2026-11")
    parser.add_argument("--out", default=str(ROOT / "client/src-tauri/keys.dev.json"))
    args = parser.parse_args()

    if args.public_file:
        public_b64 = Path(args.public_file).read_text(encoding="ascii").strip()
    else:
        public_b64 = base64.b64encode(derive_test_key().verify_key.encode()).decode("ascii")
    data = [{"key_id": args.key_id, "public_key_b64": public_b64}]
    out = Path(args.out)
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
```

Run（repo 根）：`server\.venv\Scripts\python scripts\gen_client_keyring.py`
Expected: 生成 `client/src-tauri/keys.dev.json`

- [ ] **Step 4: 实现**

`client/src-tauri/src/catalog/verify.rs`：

```rust
use base64::Engine;
use ed25519_dalek::{Signature, VerifyingKey};
use serde_json::Value;

use crate::error::CatalogError;
use crate::types::KeyEntry;

pub fn canonical_bytes(value: &Value) -> Vec<u8> {
    fn write(out: &mut String, value: &Value) {
        match value {
            Value::Object(map) => {
                let mut keys: Vec<&String> = map.keys().collect();
                keys.sort();
                out.push('{');
                for (index, key) in keys.iter().enumerate() {
                    if index > 0 {
                        out.push(',');
                    }
                    out.push_str(&serde_json::to_string(key).unwrap());
                    out.push(':');
                    write(out, &map[*key]);
                }
                out.push('}');
            }
            Value::Array(items) => {
                out.push('[');
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push(',');
                    }
                    write(out, item);
                }
                out.push(']');
            }
            other => out.push_str(&serde_json::to_string(other).unwrap()),
        }
    }
    let mut out = String::new();
    write(&mut out, value);
    out.into_bytes()
}

pub fn verify_signed(doc: &Value, keyring: &[KeyEntry]) -> Result<(), CatalogError> {
    let signature = doc.get("signature").ok_or(CatalogError::Signature)?;
    if signature.get("alg").and_then(Value::as_str) != Some("ed25519") {
        return Err(CatalogError::Signature);
    }
    let key_id = signature.get("key_id").and_then(Value::as_str).ok_or(CatalogError::Signature)?;
    let entry = keyring.iter().find(|k| k.key_id == key_id).ok_or(CatalogError::Signature)?;
    let raw_sig = base64::engine::general_purpose::STANDARD
        .decode(signature.get("value").and_then(Value::as_str).ok_or(CatalogError::Signature)?)
        .map_err(|_| CatalogError::Signature)?;
    let sig_bytes: [u8; 64] = raw_sig.try_into().map_err(|_| CatalogError::Signature)?;
    let signature = Signature::from_bytes(&sig_bytes);
    let raw_key = base64::engine::general_purpose::STANDARD
        .decode(&entry.public_key_b64)
        .map_err(|_| CatalogError::Signature)?;
    let key_bytes: [u8; 32] = raw_key.try_into().map_err(|_| CatalogError::Signature)?;
    let key = VerifyingKey::from_bytes(&key_bytes).map_err(|_| CatalogError::Signature)?;
    let mut payload = doc.clone();
    payload.as_object_mut().ok_or(CatalogError::Signature)?.remove("signature");
    key.verify_strict(&canonical_bytes(&payload), &signature)
        .map_err(|_| CatalogError::Signature)
}

#[cfg(test)]
mod tests {
    use super::canonical_bytes;

    #[test]
    fn canonical_sorts_keys_and_keeps_unicode() {
        let value = serde_json::json!({"b": 1, "a": {"d": 2, "c": 3}, "名": "值"});
        assert_eq!(
            String::from_utf8(canonical_bytes(&value)).unwrap(),
            r#"{"a":{"c":3,"d":2},"b":1,"名":"值"}"#
        );
    }
}
```

`client/src-tauri/src/catalog/mod.rs`：

```rust
pub mod verify;

use std::path::Path;

use serde_json::Value;

use crate::error::CatalogError;
use crate::types::{Catalog, CatalogEntry, CatalogIndex, CatalogShard, KeyEntry};
use verify::verify_signed;

const BUILTIN_KEYRING: &str = include_str!("../../keys.dev.json");

pub fn keyring() -> Vec<KeyEntry> {
    load_keyring(BUILTIN_KEYRING).unwrap_or_default()
}

pub fn load_keyring(raw: &str) -> Result<Vec<KeyEntry>, CatalogError> {
    serde_json::from_str(raw).map_err(CatalogError::Json)
}

fn parse_signed(doc: &Value, keyring: &[KeyEntry]) -> Result<(), CatalogError> {
    verify_signed(doc, keyring)?;
    Ok(())
}

pub fn parse_index(doc: &Value) -> Result<CatalogIndex, CatalogError> {
    let index: CatalogIndex = serde_json::from_value(doc.clone())?;
    if index.schema_version != 1 {
        return Err(CatalogError::Schema(index.schema_version.to_string()));
    }
    if index.sharding.algo != "sha256_prefix2" || index.sharding.count != 256 {
        return Err(CatalogError::Schema("sharding mismatch".into()));
    }
    Ok(index)
}

pub fn parse_shard(doc: &Value) -> Result<CatalogShard, CatalogError> {
    let shard: CatalogShard = serde_json::from_value(doc.clone())?;
    if shard.schema_version != 1 {
        return Err(CatalogError::Schema(shard.schema_version.to_string()));
    }
    Ok(shard)
}

fn read_index(dir: &Path) -> Result<Value, CatalogError> {
    let path = dir.join("index.json");
    if !path.exists() {
        return Err(CatalogError::CacheMiss);
    }
    let bytes = std::fs::read(path)?;
    Ok(serde_json::from_slice(&bytes)?)
}

pub fn load_cached(dir: &Path, keyring: &[KeyEntry]) -> Result<Catalog, CatalogError> {
    let index_value = read_index(dir)?;
    parse_signed(&index_value, keyring)?;
    let index = parse_index(&index_value)?;
    let mut entries: Vec<CatalogEntry> = Vec::new();
    for name in &index.shards {
        let bytes = std::fs::read(dir.join(name))?;
        let value: Value = serde_json::from_slice(&bytes)?;
        parse_signed(&value, keyring)?;
        entries.extend(parse_shard(&value)?.apps);
    }
    Ok(Catalog { index, entries })
}

pub async fn fetch_catalog(
    base_url: &str,
    keyring: &[KeyEntry],
    cache_dir: &Path,
) -> Result<Catalog, CatalogError> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(15))
        .build()
        .map_err(|e| CatalogError::Network(e.to_string()))?;
    let base = base_url.trim_end_matches('/');
    let bytes = client
        .get(format!("{base}/index.json"))
        .send()
        .await
        .map_err(|e| CatalogError::Network(e.to_string()))?
        .error_for_status()
        .map_err(|e| CatalogError::Network(e.to_string()))?
        .bytes()
        .await
        .map_err(|e| CatalogError::Network(e.to_string()))?;
    let index_value: Value = serde_json::from_slice(&bytes)?;
    parse_signed(&index_value, keyring)?;
    let index = parse_index(&index_value)?;

    if let Ok(cached) = load_cached(cache_dir, keyring) {
        if cached.index.generated_at > index.generated_at {
            return Err(CatalogError::Rollback(cached.index.generated_at, index.generated_at.clone()));
        }
    }

    let mut shard_values: Vec<(String, Vec<u8>)> = Vec::new();
    let mut entries = Vec::new();
    for name in &index.shards {
        let bytes = client
            .get(format!("{base}/{name}"))
            .send()
            .await
            .map_err(|e| CatalogError::Network(e.to_string()))?
            .error_for_status()
            .map_err(|e| CatalogError::Network(e.to_string()))?
            .bytes()
            .await
            .map_err(|e| CatalogError::Network(e.to_string()))?;
        let value: Value = serde_json::from_slice(&bytes)?;
        parse_signed(&value, keyring)?;
        entries.extend(parse_shard(&value)?.apps);
        shard_values.push((name.clone(), bytes.to_vec()));
    }

    std::fs::create_dir_all(cache_dir)?;
    for (name, data) in &shard_values {
        std::fs::write(cache_dir.join(name), data)?;
    }
    std::fs::write(cache_dir.join("index.json"), &bytes)?;
    Ok(Catalog { index, entries })
}
```

> `parse_signed` 里的 `canonical_bytes` 导入未使用会触发 clippy；改为 `pub use verify::verify_signed;` 后删除多余导入。`include_str!` 路径相对 `src/catalog/mod.rs`：`../../keys.dev.json`。

- [ ] **Step 5: 验证**

Run（repo 根）：`server\.venv\Scripts\python scripts\gen_client_keyring.py`
Run（workdir `client/src-tauri`）：`cargo test --test catalog_test`
Expected: 3 passed
Run（workdir `client/src-tauri`）：`cargo test`
Expected: 全部通过（含 canonical 单测）

- [ ] **Step 6: Commit**

```bash
git add client/src-tauri/src/catalog client/src-tauri/keys.dev.json scripts/gen_client_keyring.py client/src-tauri/tests/catalog_test.rs client/src-tauri/src/lib.rs && git commit -m "feat(client): catalog fetch, ed25519 verify, cache and rollback protection"
```

---

### Task 7: URL 守卫与下载（进度、哈希、MOTW、取消）

**Files:**
- Create: `client/src-tauri/src/download/mod.rs`
- Create: `client/src-tauri/src/download/guard.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/tests/download_test.rs`

**Interfaces:**
- Produces:
  - `DownloadPolicy { allowed_hosts: Vec<String>, allow_loopback: bool }`
  - `validate_download_url(&Url, &DownloadPolicy) -> Result<(), DownloadError>`
  - `safe_filename(&Url) -> String`
  - `mark_of_the_web(&Path) -> io::Result<()>`
  - `async download(entry: &CatalogEntry, policy: &DownloadPolicy, dir: &Path, cancel: &AtomicBool, progress: impl Fn(u64, Option<u64>)) -> Result<PathBuf, DownloadError>`

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/download_test.rs`：

```rust
use std::io::Cursor;
use std::sync::atomic::AtomicBool;
use std::sync::Arc;

use sha2::{Digest, Sha256};
use tiny_http::{Header, Response, Server};
use url::Url;
use winapp_updater_lib::download::guard::{safe_filename, validate_download_url, DownloadPolicy};
use winapp_updater_lib::download::mark_of_the_web;
use winapp_updater_lib::types::*;

fn policy(hosts: &[&str]) -> DownloadPolicy {
    DownloadPolicy { allowed_hosts: hosts.iter().map(|s| s.to_string()).collect(), allow_loopback: true }
}

fn serve_once(bytes: Vec<u8>, redirect: Option<String>) -> String {
    let server = Server::http("127.0.0.1:0").unwrap();
    let port = server.server_addr().to_ip().unwrap().port();
    std::thread::spawn(move || {
        for request in server.incoming_requests() {
            if let Some(location) = &redirect {
                let header = Header::from_bytes(&b"Location"[..], location.as_bytes()).unwrap();
                let _ = request.respond(Response::empty(302).with_header(header));
            } else {
                let header = Header::from_bytes(&b"Content-Type"[..], &b"application/octet-stream"[..]).unwrap();
                let _ = request.respond(Response::new(200.into(), vec![header], Cursor::new(bytes.clone()), None, None));
            }
        }
    });
    format!("http://127.0.0.1:{port}")
}

fn entry(url: &str, size: Option<u64>, sha256: Option<String>) -> CatalogEntry {
    CatalogEntry {
        key: "demo/app".into(), display_name: "Demo".into(), aliases: vec![],
        match_info: MatchInfo { publisher_names: vec!["Demo Inc.".into()], product_names: vec!["Demo".into()], exe_names: vec![], signer_subjects: vec![] },
        official_site: "https://demo.com/".into(), download_page: "https://demo.com/".into(),
        latest: Latest { version: Some("1.0".into()), release_date: None, confidence: 1.0, source_url: "https://demo.com/".into(), verified_at: "2026-11-18T00:00:00Z".into(), consecutive_hits: 2 },
        download: DownloadInfo { kind: "direct".into(), url: Some(url.into()), arch: Some("x64".into()), file_kind: Some("exe".into()), size, sha256, signature_required: false, install_args: None },
        allowed_hosts: vec!["127.0.0.1".into()],
        fallback_url: "https://demo.com/".into(), status: "active".into(), updated_at: "2026-11-18T00:00:00Z".into(),
    }
}

#[tokio::test]
async fn downloads_file_with_correct_hash_and_motw() {
    let payload = b"hello-demo".to_vec();
    let hash = hex::encode(Sha256::digest(&payload));
    let base = serve_once(payload.clone(), None);
    let dir = tempfile::tempdir().unwrap();
    let e = entry(&format!("{base}/demo.exe"), Some(payload.len() as u64), Some(hash));
    let path = winapp_updater_lib::download::download(&e, &policy(&["127.0.0.1"]), dir.path(), &AtomicBool::new(false), |_, _| {}).await.unwrap();
    assert_eq!(std::fs::read(&path).unwrap(), payload);
    let zone = std::fs::read(format!("{}:Zone.Identifier", path.display())).unwrap();
    assert!(String::from_utf8_lossy(&zone).contains("ZoneId=3"));
}

#[tokio::test]
async fn rejects_hash_mismatch_and_deletes_file() {
    let payload = b"hello-demo".to_vec();
    let base = serve_once(payload.clone(), None);
    let dir = tempfile::tempdir().unwrap();
    let e = entry(&format!("{base}/demo.exe"), Some(payload.len() as u64), Some("0".repeat(64)));
    let err = winapp_updater_lib::download::download(&e, &policy(&["127.0.0.1"]), dir.path(), &AtomicBool::new(false), |_, _| {}).await.unwrap_err();
    assert!(matches!(err, winapp_updater_lib::error::DownloadError::Hash));
}

#[test]
fn guard_rejects_ip_literal_and_http() {
    let strict = DownloadPolicy {
        allowed_hosts: vec!["demo.com".into(), "1.2.3.4".into()],
        allow_loopback: false,
    };
    assert!(validate_download_url(&Url::parse("http://demo.com/a.exe").unwrap(), &strict).is_err());
    assert!(validate_download_url(&Url::parse("https://1.2.3.4/a.exe").unwrap(), &strict).is_err());
    assert!(validate_download_url(&Url::parse("https://cdn.demo.com/a.exe").unwrap(), &strict).is_ok());
}

#[test]
fn sanitizes_filename() {
    assert_eq!(safe_filename(&Url::parse("https://demo.com/../../evil%20name.exe").unwrap()), "evil_name.exe");
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test download_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`client/src-tauri/src/download/guard.rs`：

```rust
use std::net::IpAddr;
use url::Url;

use crate::error::DownloadError;

#[derive(Debug, Clone)]
pub struct DownloadPolicy {
    pub allowed_hosts: Vec<String>,
    pub allow_loopback: bool,
}

pub fn host_allowed(host: &str, allowed_hosts: &[String]) -> bool {
    let host = host.trim_end_matches('.').to_lowercase();
    allowed_hosts.iter().any(|allowed| {
        let allowed = allowed.trim_end_matches('.').to_lowercase();
        host == allowed || host.ends_with(&format!(".{allowed}"))
    })
}

pub fn validate_download_url(url: &Url, policy: &DownloadPolicy) -> Result<(), DownloadError> {
    if url.scheme() != "https" && !(policy.allow_loopback && url.scheme() == "http") {
        return Err(DownloadError::Host(format!("scheme {}", url.scheme())));
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err(DownloadError::Host("userinfo".into()));
    }
    if let Some(port) = url.port() {
        if port != 443 && !(policy.allow_loopback && port != 0) {
            return Err(DownloadError::Host(format!("port {port}")));
        }
    }
    let host = url.host_str().ok_or_else(|| DownloadError::Host("missing host".into()))?;
    if let Ok(ip) = host.parse::<IpAddr>() {
        if !(policy.allow_loopback && ip.is_loopback()) {
            return Err(DownloadError::Host("ip literal".into()));
        }
    }
    if !host_allowed(host, &policy.allowed_hosts) {
        return Err(DownloadError::Host(host.to_string()));
    }
    Ok(())
}

pub fn safe_filename(url: &Url) -> String {
    let raw = url
        .path_segments()
        .and_then(|segments| segments.last())
        .unwrap_or("download.exe");
    let decoded = percent_decode(raw);
    let mapped: String = decoded
        .chars()
        .map(|ch| if ch.is_whitespace() { '_' } else { ch })
        .collect();
    let cleaned: String = mapped
        .chars()
        .filter(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-'))
        .collect();
    let trimmed = cleaned.trim_start_matches('.').to_string();
    if trimmed.is_empty() {
        "download.exe".into()
    } else {
        trimmed.chars().take(120).collect()
    }
}

fn percent_decode(raw: &str) -> String {
    let bytes = raw.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            if let Ok(value) = u8::from_str_radix(&raw[index + 1..index + 3], 16) {
                out.push(value);
                index += 3;
                continue;
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}
```

`client/src-tauri/src/download/mod.rs`：

```rust
pub mod guard;

use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use futures_util::StreamExt;
use sha2::{Digest, Sha256};
use url::Url;

use crate::error::DownloadError;
use crate::types::CatalogEntry;
use guard::{safe_filename, validate_download_url, DownloadPolicy};

pub use guard::{host_allowed, DownloadPolicy as Policy};

pub fn mark_of_the_web(path: &Path) -> std::io::Result<()> {
    let ads = format!("{}:Zone.Identifier", path.display());
    std::fs::write(ads, "[ZoneTransfer]\r\nZoneId=3\r\n")
}

pub async fn download(
    entry: &CatalogEntry,
    policy: &DownloadPolicy,
    dir: &Path,
    cancel: &AtomicBool,
    progress: impl Fn(u64, Option<u64>),
) -> Result<PathBuf, DownloadError> {
    let raw_url = entry.download.url.as_deref().ok_or_else(|| DownloadError::Host("no url".into()))?;
    let mut url = Url::parse(raw_url).map_err(|_| DownloadError::Host("bad url".into()))?;
    validate_download_url(&url, policy)?;

    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(60))
        .connect_timeout(Duration::from_secs(15))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|e| DownloadError::Network(e.to_string()))?;

    let mut response = client.get(url.clone()).send().await.map_err(|e| DownloadError::Network(e.to_string()))?;
    for _ in 0..5 {
        if !response.status().is_redirection() {
            break;
        }
        let location = response.headers().get("location").and_then(|v| v.to_str().ok())
            .ok_or(DownloadError::Redirects)?;
        url = url.join(location).map_err(|_| DownloadError::Redirects)?;
        validate_download_url(&url, policy)?;
        response = client.get(url.clone()).send().await.map_err(|e| DownloadError::Network(e.to_string()))?;
    }
    if !response.status().is_success() {
        return Err(DownloadError::Network(format!("status {}", response.status())));
    }

    let total = response.content_length().or(entry.download.size);
    std::fs::create_dir_all(dir)?;
    let final_path = dir.join(safe_filename(&url));
    let part_path = dir.join(format!("{}.part", safe_filename(&url)));
    let mut file = std::fs::File::create(&part_path)?;
    let mut hasher = Sha256::new();
    let mut received: u64 = 0;
    let mut stream = response.bytes_stream();
    while let Some(chunk) = stream.next().await {
        if cancel.load(Ordering::Relaxed) {
            drop(file);
            let _ = std::fs::remove_file(&part_path);
            return Err(DownloadError::Cancelled);
        }
        let chunk = chunk.map_err(|e| DownloadError::Network(e.to_string()))?;
        hasher.update(&chunk);
        file.write_all(&chunk)?;
        received += chunk.len() as u64;
        progress(received, total);
    }
    file.sync_all()?;
    drop(file);

    if let Some(expected) = entry.download.size {
        if expected != received {
            let _ = std::fs::remove_file(&part_path);
            return Err(DownloadError::Size { expected, actual: received });
        }
    }
    if let Some(expected) = &entry.download.sha256 {
        let digest = hex::encode(hasher.finalize());
        if !digest.eq_ignore_ascii_case(expected) {
            let _ = std::fs::remove_file(&part_path);
            return Err(DownloadError::Hash);
        }
    }
    let _ = std::fs::remove_file(&final_path);
    std::fs::rename(&part_path, &final_path)?;
    if let Err(err) = mark_of_the_web(&final_path) {
        tracing::warn!(?err, "failed to set mark-of-the-web");
    }
    Ok(final_path)
}
```

- [ ] **Step 4: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test download_test`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/download client/src-tauri/tests/download_test.rs client/src-tauri/src/lib.rs && git commit -m "feat(client): guarded download with hash, motw and cancellation"
```

---

### Task 8: Authenticode 校验与安装器启动

**Files:**
- Create: `client/src-tauri/src/verify.rs`
- Create: `client/src-tauri/src/install.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/tests/verify_install_test.rs`

**Interfaces:**
- Produces:
  - `SignatureStatus { Valid, NotSigned, Invalid }`、`parse_signature_status(&str) -> SignatureStatus`、`verify_signature(&Path) -> Result<SignatureStatus, VerifyError>`
  - `installer_command(&Path, &str) -> (String, Vec<String>)`、`launch_installer(&Path, &str) -> Result<(), InstallError>`

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/verify_install_test.rs`：

```rust
use std::path::Path;

use winapp_updater_lib::install::installer_command;
use winapp_updater_lib::verify::{parse_signature_status, SignatureStatus};

#[test]
fn parses_authenticode_status() {
    assert_eq!(parse_signature_status("Valid"), SignatureStatus::Valid);
    assert_eq!(parse_signature_status("NotSigned"), SignatureStatus::NotSigned);
    assert_eq!(parse_signature_status("HashMismatch"), SignatureStatus::Invalid);
    assert_eq!(parse_signature_status("garbage"), SignatureStatus::Invalid);
}

#[test]
fn builds_interactive_installer_commands() {
    let (program, args) = installer_command(Path::new(r"C:\Temp\setup.exe"), "exe");
    assert_eq!(program, "powershell");
    let joined = args.join(" ");
    assert!(joined.contains("RunAs"));
    assert!(joined.contains("C:\\Temp\\setup.exe"));

    let (_, args) = installer_command(Path::new(r"C:\Temp\setup.msi"), "msi");
    let joined = args.join(" ");
    assert!(joined.contains("msiexec"));
    assert!(joined.contains("/i"));
    assert!(!joined.contains("/qn"));
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test verify_install_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`client/src-tauri/src/verify.rs`：

```rust
use std::path::Path;

use crate::error::VerifyError;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SignatureStatus {
    Valid,
    NotSigned,
    Invalid,
}

pub fn parse_signature_status(raw: &str) -> SignatureStatus {
    match raw.trim() {
        "Valid" => SignatureStatus::Valid,
        "NotSigned" | "NotSupported" => SignatureStatus::NotSigned,
        _ => SignatureStatus::Invalid,
    }
}

#[cfg(windows)]
pub fn verify_signature(path: &Path) -> Result<SignatureStatus, VerifyError> {
    use std::process::Command;

    let escaped = path.to_string_lossy().replace('\'', "''");
    let script = format!(
        "$ErrorActionPreference='SilentlyContinue'; (Get-AuthenticodeSignature -LiteralPath '{}').Status.ToString()",
        escaped
    );
    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", &script])
        .output()
        .map_err(|e| VerifyError::Command(e.to_string()))?;
    if !output.status.success() {
        return Err(VerifyError::Command("powershell exited non-zero".into()));
    }
    Ok(parse_signature_status(&String::from_utf8_lossy(&output.stdout)))
}

#[cfg(not(windows))]
pub fn verify_signature(_path: &Path) -> Result<SignatureStatus, VerifyError> {
    Err(VerifyError::Command("windows only".into()))
}
```

`client/src-tauri/src/install.rs`：

```rust
use std::path::Path;
use std::process::Command;

use crate::error::InstallError;

fn quote_ps(path: &Path) -> String {
    path.to_string_lossy().replace('\'', "''")
}

pub fn installer_command(path: &Path, kind: &str) -> (String, Vec<String>) {
    let escaped = quote_ps(path);
    if kind == "msi" {
        let script = format!(
            "Start-Process -FilePath msiexec.exe -ArgumentList '/i','{escaped}' -Verb RunAs"
        );
        ("powershell".into(), vec!["-NoProfile".into(), "-NonInteractive".into(), "-Command".into(), script])
    } else {
        let script = format!("Start-Process -FilePath '{escaped}' -Verb RunAs");
        ("powershell".into(), vec!["-NoProfile".into(), "-NonInteractive".into(), "-Command".into(), script])
    }
}

pub fn launch_installer(path: &Path, kind: &str) -> Result<(), InstallError> {
    let (program, args) = installer_command(path, kind);
    let status = Command::new(program)
        .args(args)
        .status()
        .map_err(|e| InstallError::Launch(e.to_string()))?;
    if status.success() {
        Ok(())
    } else {
        Err(InstallError::Launch(format!("exit {:?}", status.code())))
    }
}
```

- [ ] **Step 4: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test verify_install_test`
Expected: 2 passed
Windows 手工检查（可选）：`powershell -NoProfile -Command "(Get-AuthenticodeSignature 'C:\Windows\System32\notepad.exe').Status"` 应输出 `Valid`。

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/verify.rs client/src-tauri/src/install.rs client/src-tauri/src/lib.rs client/src-tauri/tests/verify_install_test.rs && git commit -m "feat(client): authenticode status check and interactive installer launch"
```

---

### Task 9: 更新编排（分组报告 + 跳过版本）

**Files:**
- Create: `client/src-tauri/src/orchestrate.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Create: `client/src-tauri/tests/orchestrate_test.rs`

**Interfaces:**
- Produces:
  - `UpdatableItem { key, display_name, local_name, local_version, latest_version, download_type, arch, size, official_site, download_page, fallback_url, confidence }`
  - `UnidentifiedItem { local: LocalApp, reason: String }`
  - `UpdateReport { updatable, up_to_date, unidentified, skipped, catalog_generated_at, catalog_error }`
  - `build_report(&[LocalApp], &Catalog, &BTreeMap<String, Vec<String>>) -> UpdateReport`

- [ ] **Step 1: 写失败测试**

`client/src-tauri/tests/orchestrate_test.rs`：

```rust
use std::collections::BTreeMap;
use std::path::PathBuf;

use winapp_updater_lib::orchestrate::build_report;
use winapp_updater_lib::types::*;

fn entry(key: &str, product: &str, publisher: &str, version: &str) -> CatalogEntry {
    CatalogEntry {
        key: key.into(), display_name: product.into(), aliases: vec![],
        match_info: MatchInfo { publisher_names: vec![publisher.into()], product_names: vec![product.into()], exe_names: vec![], signer_subjects: vec![] },
        official_site: "https://demo.com/".into(), download_page: "https://demo.com/download".into(),
        latest: Latest { version: Some(version.into()), release_date: None, confidence: 1.0, source_url: "https://demo.com/".into(), verified_at: "2026-11-18T00:00:00Z".into(), consecutive_hits: 2 },
        download: DownloadInfo { kind: "direct".into(), url: Some("https://demo.com/a.exe".into()), arch: Some("x64".into()), file_kind: Some("exe".into()), size: Some(10), sha256: None, signature_required: true, install_args: None },
        allowed_hosts: vec!["demo.com".into()],
        fallback_url: "https://demo.com/".into(), status: "active".into(), updated_at: "2026-11-18T00:00:00Z".into(),
    }
}

fn local(name: &str, version: &str, publisher: &str) -> LocalApp {
    LocalApp {
        name: name.into(), version: Some(version.into()), publisher: Some(publisher.into()),
        product_name: Some(name.into()), exe_path: Some(PathBuf::from(r"C:\Demo\demo.exe")),
        source: Source::Registry,
    }
}

fn catalog(entries: Vec<CatalogEntry>) -> Catalog {
    Catalog {
        index: CatalogIndex {
            schema_version: 1, generated_at: "2026-11-18T08:00:00Z".into(),
            sharding: Sharding { algo: "sha256_prefix2".into(), count: 256 },
            stats: Stats { apps: entries.len() as u64, updatable: 1 },
            shards: vec!["shard-00.json".into()],
            signature: Signature { alg: "ed25519".into(), key_id: "test".into(), value: "x".into() },
        },
        entries,
    }
}

#[test]
fn groups_update_uptodate_unknown_and_skipped() {
    let entries = vec![
        entry("demo/app", "Demo App", "Demo Inc.", "2.0"),
        entry("demo/other", "Other", "Other Inc.", "1.0"),
    ];
    let apps = vec![
        local("Demo App", "1.0", "Demo Inc."),
        local("Other", "5.0", "Other Inc."),
        local("Mystery", "1.0", "Nobody"),
    ];
    let mut skip = BTreeMap::new();
    skip.insert("demo/app".to_string(), vec!["2.0".to_string()]);
    let report = build_report(&apps, &catalog(entries), &skip);
    assert!(report.updatable.is_empty());
    assert_eq!(report.skipped.len(), 1);
    assert_eq!(report.up_to_date.len(), 1);
    assert_eq!(report.unidentified.len(), 1);
}

#[test]
fn reports_update_when_latest_is_newer() {
    let report = build_report(
        &[local("Demo App", "1.0", "Demo Inc.")],
        &catalog(vec![entry("demo/app", "Demo App", "Demo Inc.", "2.0")]),
        &BTreeMap::new(),
    );
    assert_eq!(report.updatable.len(), 1);
    assert_eq!(report.updatable[0].latest_version.as_deref(), Some("2.0"));
    assert_eq!(report.updatable[0].download_type, "direct");
}

#[test]
fn incomparable_versions_go_to_unidentified() {
    let mut e = entry("demo/app", "Demo App", "Demo Inc.", "latest");
    e.latest.version = Some("latest".into());
    let report = build_report(&[local("Demo App", "1.0", "Demo Inc.")], &catalog(vec![e]), &BTreeMap::new());
    assert_eq!(report.unidentified.len(), 1);
    assert!(report.unidentified[0].reason.contains("无法比较"));
}
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `client/src-tauri`）：`cargo test --test orchestrate_test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`client/src-tauri/src/orchestrate.rs`：

```rust
use std::cmp::Ordering;
use std::collections::BTreeMap;

use serde::Serialize;

use crate::matcher::{match_app, Confidence};
use crate::types::{Catalog, LocalApp};
use crate::version::compare_str;

#[derive(Debug, Clone, Serialize)]
pub struct UpdatableItem {
    pub key: String,
    pub display_name: String,
    pub local_name: String,
    pub local_version: Option<String>,
    pub latest_version: Option<String>,
    pub download_type: String,
    pub arch: Option<String>,
    pub size: Option<u64>,
    pub official_site: String,
    pub download_page: String,
    pub fallback_url: String,
    pub confidence: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct UnidentifiedItem {
    pub local: LocalApp,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct UpdateReport {
    pub updatable: Vec<UpdatableItem>,
    pub up_to_date: Vec<UpdatableItem>,
    pub unidentified: Vec<UnidentifiedItem>,
    pub skipped: Vec<UpdatableItem>,
    pub catalog_generated_at: Option<String>,
    pub catalog_error: Option<String>,
}

fn to_item(app: &LocalApp, entry: &crate::types::CatalogEntry, confidence: Confidence) -> UpdatableItem {
    UpdatableItem {
        key: entry.key.clone(),
        display_name: entry.display_name.clone(),
        local_name: app.name.clone(),
        local_version: app.version.clone(),
        latest_version: entry.latest.version.clone(),
        download_type: entry.download.kind.clone(),
        arch: entry.download.arch.clone(),
        size: entry.download.size,
        official_site: entry.official_site.clone(),
        download_page: entry.download_page.clone(),
        fallback_url: entry.fallback_url.clone(),
        confidence: match confidence {
            Confidence::High => "high",
            Confidence::Medium => "medium",
            Confidence::Low => "low",
        }.to_string(),
    }
}

pub fn build_report(
    apps: &[LocalApp],
    catalog: &Catalog,
    skip_versions: &BTreeMap<String, Vec<String>>,
) -> UpdateReport {
    let mut updatable = Vec::new();
    let mut up_to_date = Vec::new();
    let mut unidentified = Vec::new();
    let mut skipped = Vec::new();

    for app in apps {
        let Some(result) = match_app(app, &catalog.entries) else {
            unidentified.push(UnidentifiedItem {
                local: app.clone(),
                reason: "未在官方应用目录中找到匹配项".into(),
            });
            continue;
        };
        let entry = result.entry;
        let item = to_item(app, entry, result.confidence);
        let Some(latest) = entry.latest.version.clone() else {
            if entry.download.kind == "landing" {
                updatable.push(item);
            } else {
                unidentified.push(UnidentifiedItem {
                    local: app.clone(),
                    reason: "目录条目缺少版本信息".into(),
                });
            }
            continue;
        };
        let Some(local_version) = app.version.clone() else {
            unidentified.push(UnidentifiedItem {
                local: app.clone(),
                reason: "本机应用缺少版本信息".into(),
            });
            continue;
        };
        match compare_str(&local_version, &latest) {
            None => unidentified.push(UnidentifiedItem {
                local: app.clone(),
                reason: format!("版本格式无法比较：{local_version} vs {latest}"),
            }),
            Some(Ordering::Less) => {
                let is_skipped = skip_versions
                    .get(&entry.key)
                    .map(|list| list.iter().any(|v| v == &latest))
                    .unwrap_or(false);
                if is_skipped {
                    skipped.push(item);
                } else {
                    updatable.push(item);
                }
            }
            Some(_) => up_to_date.push(item),
        }
    }

    UpdateReport {
        updatable,
        up_to_date,
        unidentified,
        skipped,
        catalog_generated_at: Some(catalog.index.generated_at.clone()),
        catalog_error: None,
    }
}
```

- [ ] **Step 4: 验证**

Run（workdir `client/src-tauri`）：`cargo test --test orchestrate_test`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/orchestrate.rs client/src-tauri/src/lib.rs client/src-tauri/tests/orchestrate_test.rs && git commit -m "feat(client): update report orchestration"
```

---

### Task 10: Tauri IPC 命令与主窗口 UI

**Files:**
- Create: `client/src-tauri/src/commands.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Modify: `client/src/App.svelte`
- Modify: `client/src/lib/`（按模板实际路径放置 stores/types）
- Create: `client/src/lib/types.ts`

**Interfaces:**
- Produces IPC：`get_settings`、`save_settings`、`scan_apps`、`check_updates`、`download_update`、`install_update`、`skip_version`、`unskip_version`、`open_url`、`get_catalog_status`；事件 `download://progress`、`download://state`、`catalog://updated`、`log://warning`。

- [ ] **Step 1: 实现 State 与命令**

`client/src-tauri/src/commands.rs`：

```rust
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Emitter, State};

use crate::catalog;
use crate::download::guard::DownloadPolicy;
use crate::error::AppError;
use crate::install;
use crate::orchestrate::{build_report, UpdateReport};
use crate::scan::registry::{build_apps, scan_registry};
use crate::scan::shortcuts::{build_portable_apps, scan_desktop_shortcuts};
use crate::state::{data_dir, load_settings, save_settings as persist_settings, Settings};
use crate::types::{Catalog, LocalApp};
use crate::verify::{verify_signature, SignatureStatus};

pub struct AppState {
    pub data_dir: PathBuf,
    pub settings: Mutex<Settings>,
    pub catalog: Mutex<Option<Catalog>>,
    pub cancel: Mutex<Option<Arc<AtomicBool>>>,
}

impl AppState {
    pub fn new() -> Self {
        let dir = data_dir();
        let settings = load_settings(&dir);
        Self {
            data_dir: dir,
            settings: Mutex::new(settings),
            catalog: Mutex::new(None),
            cancel: Mutex::new(None),
        }
    }
}

#[derive(Serialize)]
pub struct ScanResult {
    pub apps: Vec<LocalApp>,
    pub filtered: usize,
}

#[tauri::command]
pub fn get_settings(state: State<'_, AppState>) -> Settings {
    state.settings.lock().unwrap().clone()
}

#[tauri::command]
pub fn save_settings(state: State<'_, AppState>, settings: Settings) -> Result<(), AppError> {
    persist_settings(&state.data_dir, &settings)
        .map_err(|e| AppError::new("E_STATE", e.to_string()))?;
    *state.settings.lock().unwrap() = settings;
    Ok(())
}

#[tauri::command]
pub fn scan_apps() -> Result<ScanResult, AppError> {
    let raw = scan_registry().map_err(|e| AppError::new("E_SCAN_REGISTRY", e.to_string()))?;
    let (mut apps, filtered) = build_apps(raw);
    let seen: std::collections::HashSet<String> = apps
        .iter()
        .filter_map(|a| a.exe_path.as_ref())
        .map(|p| p.to_string_lossy().to_lowercase())
        .collect();
    if let Ok(infos) = scan_desktop_shortcuts() {
        let (portable, skipped) = build_portable_apps(infos, &seen);
        apps.extend(portable);
        Ok(ScanResult { apps, filtered: filtered + skipped })
    } else {
        Ok(ScanResult { apps, filtered })
    }
}

#[tauri::command]
pub async fn check_updates(
    app: AppHandle,
    state: State<'_, AppState>,
    force_catalog_refresh: bool,
) -> Result<UpdateReport, AppError> {
    let settings = state.settings.lock().unwrap().clone();
    let mut catalog_error = None;
    let cache_dir = state.data_dir.join("catalog");
    let cache_is_fresh = std::fs::metadata(cache_dir.join("index.json"))
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.elapsed().ok())
        .map(|age| age < Duration::from_secs(24 * 3600))
        .unwrap_or(false);
    let should_fetch = force_catalog_refresh
        || state.catalog.lock().unwrap().is_none()
        || !cache_is_fresh;
    let refreshed = if should_fetch {
        let base = settings
            .catalog_url
            .rsplit_once('/')
            .map(|(base, _)| base.to_string())
            .ok_or_else(|| AppError::new("E_CATALOG_NETWORK", "invalid catalog url"))?;
        let keyring = catalog::keyring();
        match catalog::fetch_catalog(&base, &keyring, &cache_dir).await {
            Ok(catalog) => {
                let _ = app.emit("catalog://updated", &catalog.index.generated_at);
                Some(catalog)
            }
            Err(err) => {
                catalog_error = Some(err.to_string());
                catalog::load_cached(&cache_dir, &keyring).ok()
            }
        }
    } else {
        let keyring = catalog::keyring();
        catalog::load_cached(&cache_dir, &keyring)
            .ok()
            .or_else(|| state.catalog.lock().unwrap().clone())
    };

    let Some(catalog) = refreshed else {
        return Err(AppError::new("E_CATALOG_NETWORK", catalog_error.clone().unwrap_or_default()));
    };
    *state.catalog.lock().unwrap() = Some(catalog.clone());

    let scan = scan_apps()?;
    let mut report = build_report(&scan.apps, &catalog, &settings.skip_versions);
    report.catalog_error = catalog_error;
    Ok(report)
}

#[tauri::command]
pub async fn download_update(
    app: AppHandle,
    state: State<'_, AppState>,
    key: String,
) -> Result<String, AppError> {
    let settings = state.settings.lock().unwrap().clone();
    let catalog = state.catalog.lock().unwrap().clone()
        .ok_or_else(|| AppError::new("E_CATALOG_NETWORK", "catalog not loaded"))?;
    let entry = catalog.entries.iter().find(|e| e.key == key)
        .ok_or_else(|| AppError::new("E_DOWNLOAD_HOST", "entry not found"))?
        .clone();
    let version = entry.latest.version.clone().unwrap_or_else(|| "unknown".into());
    let dir = state.data_dir.join("downloads").join(entry.key.replace('/', "_")).join(&version);
    let cancel = Arc::new(AtomicBool::new(false));
    *state.cancel.lock().unwrap() = Some(Arc::clone(&cancel));
    let policy = DownloadPolicy { allowed_hosts: entry.allowed_hosts.clone(), allow_loopback: false };
    let handle = app.clone();
    let state_key = entry.key.clone();
    let event_key = key.clone();
    let path = crate::download::download(&entry, &policy, &dir, &cancel, move |received, total| {
        let _ = handle.emit("download://progress", serde_json::json!({
            "key": state_key, "received": received, "total": total
        }));
    })
    .await
    .map_err(|e| {
        let _ = app.emit("download://state", serde_json::json!({ "key": event_key, "state": "failed" }));
        AppError::new("E_DOWNLOAD", e.to_string())
    })?;
    *state.cancel.lock().unwrap() = None;
    let _ = app.emit("download://state", serde_json::json!({ "key": key, "state": "downloaded" }));

    if settings.require_signature || entry.download.signature_required {
        match verify_signature(&path) {
            Ok(SignatureStatus::Valid) => {}
            Ok(status) => {
                let _ = std::fs::remove_file(&path);
                return Err(AppError::new("E_DOWNLOAD_SIGNATURE", format!("{status:?}")));
            }
            Err(err) => {
                let _ = std::fs::remove_file(&path);
                return Err(AppError::new("E_DOWNLOAD_SIGNATURE", err.to_string()));
            }
        }
    }
    Ok(path.to_string_lossy().to_string())
}

#[tauri::command]
pub fn install_update(state: State<'_, AppState>, key: String) -> Result<(), AppError> {
    let catalog = state.catalog.lock().unwrap().clone()
        .ok_or_else(|| AppError::new("E_INSTALL_LAUNCH", "catalog not loaded"))?;
    let entry = catalog.entries.iter().find(|e| e.key == key)
        .ok_or_else(|| AppError::new("E_INSTALL_LAUNCH", "entry not found"))?;
    let version = entry.latest.version.clone().unwrap_or_else(|| "unknown".into());
    let dir = state.data_dir.join("downloads").join(entry.key.replace('/', "_")).join(&version);
    let kind = entry.download.file_kind.clone().unwrap_or_else(|| "exe".into());
    let file = std::fs::read_dir(&dir).ok()
        .and_then(|it| {
            it.filter_map(|e| e.ok())
                .map(|e| e.path())
                .find(|p| {
                    let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
                    !name.ends_with(".part")
                        && name.to_lowercase().ends_with(&format!(".{kind}"))
                })
        })
        .ok_or_else(|| AppError::new("E_INSTALL_LAUNCH", "installer not downloaded"))?;
    install::launch_installer(&file, &kind)
        .map_err(|e| AppError::new("E_INSTALL_LAUNCH", e.to_string()))
}

#[tauri::command]
pub fn cancel_download(state: State<'_, AppState>) -> Result<(), AppError> {
    if let Some(flag) = state.cancel.lock().unwrap().as_ref() {
        flag.store(true, Ordering::Relaxed);
    }
    Ok(())
}

#[tauri::command]
pub fn skip_version(state: State<'_, AppState>, key: String, version: String) -> Result<(), AppError> {
    let mut settings = state.settings.lock().unwrap();
    settings.skip_versions.entry(key).or_default().push(version);
    persist_settings(&state.data_dir, &settings)
        .map_err(|e| AppError::new("E_STATE", e.to_string()))
}

#[tauri::command]
pub fn unskip_version(state: State<'_, AppState>, key: String) -> Result<(), AppError> {
    let mut settings = state.settings.lock().unwrap();
    settings.skip_versions.remove(&key);
    persist_settings(&state.data_dir, &settings)
        .map_err(|e| AppError::new("E_STATE", e.to_string()))
}

#[tauri::command]
pub fn open_url(url: String) -> Result<(), AppError> {
    let parsed = url::Url::parse(&url).map_err(|_| AppError::new("E_SCHEME", "invalid url"))?;
    if parsed.scheme() != "https" {
        return Err(AppError::new("E_SCHEME", "only https allowed"));
    }
    open::that(parsed.as_str()).map_err(|e| AppError::new("E_OPEN", e.to_string()))
}

#[tauri::command]
pub fn get_catalog_status(state: State<'_, AppState>) -> serde_json::Value {
    let catalog = state.catalog.lock().unwrap();
    match catalog.as_ref() {
        Some(c) => serde_json::json!({
            "generated_at": c.index.generated_at,
            "apps": c.index.stats.apps,
            "key_id": c.index.signature.key_id,
        }),
        None => serde_json::json!({ "generated_at": null }),
    }
}
```

在 `lib.rs` 注册状态与命令：

```rust
pub mod commands;

pub fn run() {
    tauri::Builder::default()
        .manage(commands::AppState::new())
        .invoke_handler(tauri::generate_handler![
            commands::get_settings,
            commands::save_settings,
            commands::scan_apps,
            commands::check_updates,
            commands::download_update,
            commands::install_update,
            commands::cancel_download,
            commands::skip_version,
            commands::unskip_version,
            commands::open_url,
            commands::get_catalog_status,
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
```

> 下载使用 `state.cancel` 中的 `Arc<AtomicBool>`：`cancel_download` 将其置为 true，`download` 在下一个分块前返回 `DownloadError::Cancelled`；失败时命令清空该槽位并发出 `download://state`。

- [ ] **Step 2: 实现 UI**

`client/src/lib/types.ts`：

```ts
export type Source = "registry" | "shortcut";

export interface LocalApp {
  name: string;
  version: string | null;
  publisher: string | null;
  product_name: string | null;
  exe_path: string | null;
  source: Source;
}

export interface UpdatableItem {
  key: string;
  display_name: string;
  local_name: string;
  local_version: string | null;
  latest_version: string | null;
  download_type: "direct" | "landing" | "unavailable";
  arch: string | null;
  size: number | null;
  official_site: string;
  download_page: string;
  fallback_url: string;
  confidence: "high" | "medium" | "low";
}

export interface UnidentifiedItem { local: LocalApp; reason: string }

export interface UpdateReport {
  updatable: UpdatableItem[];
  up_to_date: UpdatableItem[];
  unidentified: UnidentifiedItem[];
  skipped: UpdatableItem[];
  catalog_generated_at: string | null;
  catalog_error: string | null;
}
```

`client/src/App.svelte`：

```svelte
<script lang="ts">
  import { invoke } from "@tauri-apps/api/core";
  import { listen } from "@tauri-apps/api/event";
  import type { UpdateReport } from "./lib/types";
  import { onMount } from "svelte";

  let report: UpdateReport | null = null;
  let busy = false;
  let error = "";
  let progress: Record<string, { received: number; total: number | null }> = {};
  let settingsOpen = false;
  let settings: any = null;

  onMount(async () => {
    settings = await invoke("get_settings");
    await listen<{ key: string; received: number; total: number | null }>("download://progress", (event) => {
      progress = { ...progress, [event.payload.key]: event.payload };
    });
    await refresh(false);
  });

  async function refresh(force = true) {
    busy = true;
    error = "";
    try {
      report = await invoke<UpdateReport>("check_updates", { forceCatalogRefresh: force });
    } catch (e: any) {
      error = e?.message ?? String(e);
    } finally {
      busy = false;
    }
  }

  async function download(key: string) {
    try {
      await invoke("download_update", { key });
    } catch (e: any) {
      error = e?.message ?? String(e);
    }
  }

  async function install(key: string) {
    try {
      await invoke("install_update", { key });
    } catch (e: any) {
      error = e?.message ?? String(e);
    }
  }

  function openSite(url: string) {
    invoke("open_url", { url }).catch((e) => (error = e?.message ?? String(e)));
  }

  function sizeText(bytes: number | null) {
    if (!bytes) return "";
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  }

  function confText(confidence: string) {
    return confidence === "low" ? "（可能不是同一应用）" : "";
  }

  async function save() {
    await invoke("save_settings", { settings });
    settingsOpen = false;
    await refresh(false);
  }
</script>

<main>
  <header>
    <h1>应用更新检查</h1>
    <div class="actions">
      <button onclick={() => refresh(true)} disabled={busy}>{busy ? "检查中…" : "检查更新"}</button>
      <button onclick={() => (settingsOpen = !settingsOpen)}>设置</button>
    </div>
  </header>

  {#if report?.catalog_error}
    <p class="banner">目录更新失败，正在使用缓存：{report.catalog_error}</p>
  {/if}
  {#if error}<p class="error">{error}</p>{/if}

  {#if settingsOpen && settings}
    <section class="settings">
      <label>目录地址 <input bind:value={settings.catalog_url} /></label>
      <label><input type="checkbox" bind:checked={settings.auto_check_on_start} /> 启动时自动检查</label>
      <label><input type="checkbox" bind:checked={settings.require_signature} /> 强制校验安装包数字签名</label>
      <label>下载并发 <input type="number" min="1" max="4" bind:value={settings.download_concurrency} /></label>
      <label><input type="checkbox" bind:checked={settings.opt_in_report} /> 匿名上报未识别应用（默认关闭）</label>
      <button onclick={save}>保存</button>
    </section>
  {/if}

  {#if report}
    <section>
      <h2>可更新（{report.updatable.length}）</h2>
      {#each report.updatable as item (item.key)}
        <div class="row">
          <div>
            <strong>{item.display_name}</strong> {confText(item.confidence)}
            <div class="muted">{item.local_version ?? "?"} → {item.latest_version ?? "查看官网"} · {sizeText(item.size)}</div>
          </div>
          <div class="row-actions">
            {#if item.download_type === "direct"}
              <button onclick={() => download(item.key)} disabled={progress[item.key] != null}>下载</button>
              <button onclick={() => install(item.key)}>下载并安装</button>
            {/if}
            <button onclick={() => openSite(item.download_page)}>打开官网</button>
            {#if item.latest_version}
              <button onclick={() => invoke("skip_version", { key: item.key, version: item.latest_version }).then(() => refresh(false))}>跳过</button>
            {/if}
          </div>
          {#if progress[item.key]}
            <progress value={progress[item.key].received} max={progress[item.key].total ?? undefined}></progress>
          {/if}
        </div>
      {/each}

      <h2>已是最新（{report.up_to_date.length}）</h2>
      {#each report.up_to_date as item (item.key)}
        <div class="row muted">{item.display_name} · {item.local_version}</div>
      {/each}

      <h2>未识别（{report.unidentified.length}）</h2>
      {#each report.unidentified as item}
        <div class="row"><span>{item.local.name} · {item.reason}</span></div>
      {/each}

      {#if report.skipped.length}
        <h2>已跳过（{report.skipped.length}）</h2>
        {#each report.skipped as item (item.key)}
          <div class="row muted">{item.display_name} · {item.latest_version}
            <button onclick={() => invoke("unskip_version", { key: item.key }).then(() => refresh(false))}>取消跳过</button>
          </div>
        {/each}
      {/if}
    </section>
  {/if}
</main>

<style>
  main { padding: 20px; font-family: "Microsoft YaHei", sans-serif; color: #1f2328; }
  header { display: flex; justify-content: space-between; align-items: center; }
  h1 { font-size: 20px; margin: 0 0 12px; }
  h2 { font-size: 15px; margin: 20px 0 8px; }
  .row { display: flex; justify-content: space-between; gap: 12px; padding: 8px 0; border-bottom: 1px solid #eaecef; flex-wrap: wrap; }
  .row-actions { display: flex; gap: 6px; }
  .muted { color: #6a737d; font-size: 12px; }
  .banner { background: #fff8e1; padding: 8px 12px; border-radius: 6px; }
  .error { background: #ffebe9; padding: 8px 12px; border-radius: 6px; }
  .settings { background: #f6f8fa; padding: 12px; border-radius: 8px; display: grid; gap: 8px; }
  button { padding: 4px 10px; }
</style>
```

- [ ] **Step 3: 验证**

Run（workdir `client`）：`npm run build`
Expected: 前端构建成功
Run（workdir `client/src-tauri`）：`cargo check; cargo clippy -- -D warnings; cargo test`
Expected: 全部通过（`cargo check` 会暴露 Tauri 命令参数命名问题：JS 侧 `forceCatalogRefresh` 映射 Rust 的 `force_catalog_refresh`）

- [ ] **Step 4: 手工冒烟**

准备本地目录产物：`server\.venv\Scripts\python scripts\build_catalog.py --seeds server\seeds --out build\public\current --test-key`
启动静态服务：`docker compose -f deploy/docker-compose.yml up -d static`
把设置里的 `catalog_url` 改为 `http://localhost:8080/current/index.json`（开发态），`npm run tauri dev`，确认列表可展示、能打开官网。
Expected: 主窗口显示分组；无崩溃。

- [ ] **Step 5: Commit**

```bash
git add client/src client/src-tauri/src/commands.rs client/src-tauri/src/lib.rs && git commit -m "feat(client): tauri commands and main window ui"
```

---

### Task 11: 日志、打包与验收清单

**Files:**
- Modify: `client/src-tauri/src/main.rs`（日志初始化）
- Modify: `client/src-tauri/tauri.conf.json`
- Create: `docs/验收清单.md`
- Create: `client/README.md`

**Interfaces:**
- Produces：NSIS per-user 安装包；滚动日志 `%LOCALAPPDATA%\winapp-updater\logs\`；验收清单。

- [ ] **Step 1: 日志初始化**

`client/src-tauri/src/main.rs`：

```rust
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    let log_dir = dirs::data_local_dir()
        .unwrap_or_else(|| std::path::PathBuf::from("."))
        .join("winapp-updater")
        .join("logs");
    std::fs::create_dir_all(&log_dir).ok();
    let file_appender = tracing_appender::rolling::daily(&log_dir, "client.log");
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "info".into()),
        )
        .with_writer(file_appender)
        .init();
    winapp_updater_lib::run();
}
```

`main.rs` 需要 `dirs`/`tracing` 依赖（Task 1 已加）。

- [ ] **Step 2: tauri 配置**

`client/src-tauri/tauri.conf.json` 关键字段：

```json
{
  "productName": "winapp-updater",
  "version": "0.1.0",
  "identifier": "com.winappupdater.desktop",
  "app": {
    "windows": [
      { "title": "应用更新检查", "width": 1000, "height": 680, "minWidth": 820, "minHeight": 560 }
    ],
    "security": { "csp": "default-src 'self'; style-src 'self' 'unsafe-inline'" }
  },
  "bundle": {
    "active": true,
    "targets": ["nsis"],
    "windows": { "nsis": { "installMode": "currentUser" } }
  }
}
```

Run（workdir `client`）：`npm run tauri build`
Expected: 产出 NSIS 安装包（`client/src-tauri/target/release/bundle/nsis/`）

- [ ] **Step 3: 写验收清单**

`docs/验收清单.md`：

```markdown
# 客户端验收清单（手工，干净 Win10 1809+ / Win11 x64）

## 1. 扫描
- [ ] 首次启动列出已安装第三方应用；微软运行库/更新补丁/商店组件未出现。
- [ ] 有桌面快捷方式的便携版出现在列表中。
- [ ] 同一应用不重复出现（注册表 + 快捷方式去重）。

## 2. 目录
- [ ] 断网启动：使用缓存 + 横幅提示，不崩溃。
- [ ] 手工篡改缓存 index.json 后启动：提示配置校验失败，不加载。
- [ ] 目录 generated_at 比缓存旧时拒绝（防回滚）。

## 3. 匹配与版本
- [ ] 中文名/别名应用能匹配（如 微信、WPS）。
- [ ] 低置信匹配显示“可能不是同一应用”。
- [ ] 无法比较的版本只显示官网入口，不给下载。

## 4. 下载与安装
- [ ] 下载进度条推进，可取消；取消后 .part 清理。
- [ ] 篡改安装包导致 SHA-256 不一致：报错并删除文件。
- [ ] 数字签名无效/未签名：报错并删除文件，无“仍要安装”入口。
- [ ] 下载后文件带 Zone.Identifier（SmartScreen 生效）。
- [ ] 安装器交互启动（有 UAC 提示）；取消 UAC 后应用仍为“可更新”。
- [ ] 安装完成后复扫，版本号更新。

## 5. 设置与状态
- [ ] 设置保存后重启仍生效（含目录地址、签名开关、跳过版本）。
- [ ] 跳过某版本后该版本不再出现在“可更新”，可从“已跳过”恢复。
- [ ] 日志文件写入 %LOCALAPPDATA%\winapp-updater\logs。

## 6. 安装包
- [ ] per-user 安装无需管理员；卸载干净。
- [ ] 无 WebView2 的旧系统提示安装 WebView2。
```

- [ ] **Step 4: 收尾验证**

Run（workdir `client/src-tauri`）：`cargo fmt --check; cargo clippy -- -D warnings; cargo test`
Run（workdir `client`）：`npm run build`
Expected: 全部通过；未处理 `warning: unused`。

- [ ] **Step 5: Commit**

```bash
git add client/src-tauri/src/main.rs client/src-tauri/tauri.conf.json docs/验收清单.md client/README.md && git commit -m "chore(client): logging, nsis packaging and acceptance checklist"
```

---

## 计划完成标准（Plan 3 DoD）

1. 纯逻辑模块（version/matcher/scan 过滤/orchestrate/catalog 验签/download 守卫）测试全绿，可在 CI 的 Windows runner 上跑。
2. 客户端能从本地静态目录拉取、验签、展示分组；下载/校验/安装/复扫流程在验收清单上全部通过。
3. 配置验签失败、域名越界、哈希/签名失败均拒绝且无绕过入口。
4. `cargo clippy -D warnings`、`cargo fmt --check`、`npm run build`、`npm run tauri build` 全部通过。
5. 本地状态文件均为原子写；日志按天滚动。
