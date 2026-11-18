# winapp-updater — Plan 4: Integration, Hardening & Release (M4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把双端串成可验收的闭环：本地静态目录 + 假安装包的自动化端到端测试、真实抓取器集成测试、证据清理、目录拉取重试、运维手册、发布流水线与虚机验收记录。

**Architecture:** 复用 Plan 1–3 的模块；新增一个跨模块 Rust 集成测试（目录验签 → 匹配 → 下载 → 哈希）与一个 Playwright 集成测试（本地站点）；服务端增加维护任务；CI 增加 release 流水线。

**Tech Stack:** 同前 + GitHub Actions（tag 触发）、Docker、Playwright（仅集成测试）。

**Spec:** `docs/详细设计说明书.md` 第 8、9、10 节

## Global Constraints

（逐条适用，不得放宽）Windows 10 1809+/11 x64；`schema_version=1`；`sha256_prefix2`/256 分片；Ed25519 + 规范化 JSON + `key_id` 白名单；仅 HTTPS、host 白名单、≤5 跳逐跳校验、拒绝 IP 字面量/私网/环回/元数据（测试循环回环需 `allow_loopback` 显式开启）；size → SHA-256 → Authenticode，失败即删且无绕过；交互式安装；`consecutive_hits>=2`；版本只升不降，不可比较不判更新；目录自动拉取 ≤1 次/24h；下载并发默认 2；零遥测默认；不做 Store/托盘/静默/自更新/zip；zh-CN；证据保留 30 天。

---

### Task 1: 可重复的本地端到端夹具（目录 + 安装包）

**Files:**
- Create: `scripts/make_e2e_fixture.py`
- Create: `build/e2e/`（生成物，gitignore 已忽略 `build/`）

**Interfaces:**
- Consumes: `server/app/catalog_build.py`、`server/app/sign.py`。
- Produces：`build/e2e/catalog/{index.json, shard-xx.json}`、`build/e2e/files/demo-setup.exe`（内容为固定字节）、`build/e2e/meta.json`（含 sha256、size、目录路径）。

- [ ] **Step 1: 写脚本**

`scripts/make_e2e_fixture.py`：

```python
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.catalog_build import build_catalog_files  # noqa: E402
from app.sign import derive_test_key  # noqa: E402

OUT = ROOT / "build" / "e2e"
PAYLOAD = b"winapp-updater-e2e-installer" * 64


def main() -> None:
    files_dir = OUT / "files"
    catalog_dir = OUT / "catalog"
    files_dir.mkdir(parents=True, exist_ok=True)
    catalog_dir.mkdir(parents=True, exist_ok=True)
    installer = files_dir / "demo-setup.exe"
    installer.write_bytes(PAYLOAD)
    digest = hashlib.sha256(PAYLOAD).hexdigest()

    entry = {
        "key": "demo/app",
        "display_name": "Demo App",
        "aliases": ["演示程序"],
        "match": {"publisher_names": ["Demo Inc."], "product_names": ["Demo App"], "exe_names": ["demo.exe"]},
        "official_site": "https://demo.example/",
        "download_page": "https://demo.example/download",
        "latest": {
            "version": "9.9.9",
            "release_date": "2026-11-18",
            "confidence": 1.0,
            "source_url": "https://demo.example/download",
            "verified_at": "2026-11-18T00:00:00Z",
            "consecutive_hits": 2,
        },
        "download": {
            "type": "direct",
            "url": "https://demo.example/download/demo-setup.exe",
            "arch": "x64",
            "kind": "exe",
            "size": len(PAYLOAD),
            "sha256": digest,
            "signature_required": False,
            "install_args": None,
        },
        "allowed_hosts": ["demo.example", "127.0.0.1"],
        "fallback_url": "https://demo.example/download",
        "status": "active",
        "updated_at": "2026-11-18T00:00:00Z",
    }
    key = derive_test_key()
    catalog = build_catalog_files(
        [entry], key, "test-2026-11",
        datetime(2026, 11, 18, 8, 0, tzinfo=timezone.utc),
    )
    for name, data in catalog.items():
        (catalog_dir / name).write_bytes(data)
    (OUT / "meta.json").write_text(json.dumps({
        "sha256": digest, "size": len(PAYLOAD),
        "catalog_dir": str(catalog_dir), "files_dir": str(files_dir),
    }, indent=2), encoding="utf-8")
    print("fixture ready:", OUT)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 运行**

Run（repo 根）：`server\.venv\Scripts\python scripts\make_e2e_fixture.py`
Expected: 生成 `build/e2e/catalog/index.json` 与一个 `shard-xx.json`，`meta.json` 含 sha256。

- [ ] **Step 3: Commit**

```bash
git add scripts/make_e2e_fixture.py && git commit -m "test: e2e fixture generator for catalog and installer"
```

---

### Task 2: 客户端端到端集成测试（验签 → 匹配 → 下载 → 哈希）

**Files:**
- Create: `client/src-tauri/tests/e2e_local_test.rs`

**Interfaces:**
- Consumes: `catalog::{fetch_catalog, load_cached}`、`orchestrate::build_report`、`download::download`、`scripts/make_e2e_fixture.py` 的产物。
- Produces：一个 `#[ignore]` 的集成测试（需先运行夹具脚本），在 CI 的 `integration` job 中执行。

- [ ] **Step 1: 写测试**

`client/src-tauri/tests/e2e_local_test.rs`：

```rust
use std::collections::BTreeMap;
use std::collections::HashMap;
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;

use base64::Engine;
use tiny_http::{Header, Response, Server};
use winapp_updater_lib::catalog::{fetch_catalog, load_cached};
use winapp_updater_lib::download::guard::DownloadPolicy;
use winapp_updater_lib::orchestrate::build_report;
use winapp_updater_lib::types::*;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn test_keyring() -> Vec<KeyEntry> {
    let key = ed25519_dalek::SigningKey::from_bytes(&[7u8; 32]);
    vec![KeyEntry {
        key_id: "test-2026-11".into(),
        public_key_b64: base64::engine::general_purpose::STANDARD.encode(key.verifying_key().to_bytes()),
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
                    let header = Header::from_bytes(&b"Content-Type"[..], &b"application/octet-stream"[..]).unwrap();
                    let _ = request.respond(Response::new(200.into(), vec![header], Cursor::new(bytes.clone()), Some(bytes.len()), None));
                }
                None => { let _ = request.respond(Response::empty(404)); }
            }
        }
    });
    format!("http://127.0.0.1:{port}")
}

#[tokio::test]
#[ignore = "run scripts/make_e2e_fixture.py first"]
async fn end_to_end_from_fixture_to_verified_download() {
    let fixture = repo_root().join("build/e2e");
    if !fixture.join("catalog/index.json").exists() {
        panic!("run scripts/make_e2e_fixture.py first");
    }
    let mut files: HashMap<String, Vec<u8>> = HashMap::new();
    let catalog_dir = fixture.join("catalog");
    for entry in std::fs::read_dir(&catalog_dir).unwrap().flatten() {
        files.insert(entry.file_name().to_string_lossy().to_string(), std::fs::read(entry.path()).unwrap());
    }
    for entry in std::fs::read_dir(fixture.join("files")).unwrap().flatten() {
        files.insert(format!("files/{}", entry.file_name().to_string_lossy()), std::fs::read(entry.path()).unwrap());
    }
    let base = serve(files);

    let cache = tempfile::tempdir().unwrap();
    let catalog = fetch_catalog(&base, &test_keyring(), cache.path()).await.unwrap();
    let cached = load_cached(cache.path(), &test_keyring()).unwrap();
    assert_eq!(cached.entries.len(), catalog.entries.len());

    let app = LocalApp {
        name: "Demo App".into(),
        version: Some("1.0.0".into()),
        publisher: Some("Demo Inc.".into()),
        product_name: Some("Demo App".into()),
        exe_path: Some(PathBuf::from(r"C:\Demo\demo.exe")),
        source: Source::Registry,
    };
    let report = build_report(&[app], &catalog, &BTreeMap::new());
    assert_eq!(report.updatable.len(), 1);
    let item = &report.updatable[0];
    assert_eq!(item.latest_version.as_deref(), Some("9.9.9"));

    let mut entry = catalog.entries.iter().find(|e| e.key == "demo/app").unwrap().clone();
    entry.download.url = Some(format!("{base}/files/demo-setup.exe"));
    let policy = DownloadPolicy { allowed_hosts: vec!["127.0.0.1".into()], allow_loopback: true };
    let dir = tempfile::tempdir().unwrap();
    let path = winapp_updater_lib::download::download(
        &entry, &policy, dir.path(), &AtomicBool::new(false), |_, _| {},
    ).await.unwrap();
    assert_eq!(std::fs::metadata(&path).unwrap().len(), entry.download.size.unwrap());
    assert!(Path::new(&path).exists());
    assert!(!std::fs::read(format!("{}:Zone.Identifier", path.display())).unwrap().is_empty());
}
```

- [ ] **Step 2: 运行**

Run（repo 根）：`server\.venv\Scripts\python scripts\make_e2e_fixture.py`
Run（workdir `client/src-tauri`）：`cargo test --test e2e_local_test -- --ignored --nocapture`
Expected: PASS（下载文件大小与配置一致，MOTW 存在）

- [ ] **Step 3: Commit**

```bash
git add client/src-tauri/tests/e2e_local_test.rs && git commit -m "test(client): end-to-end fixture to verified download"
```

---

### Task 3: 真实抓取器集成测试（Playwright + 本地站点）

**Files:**
- Create: `server/tests/fixtures/site/index.html`
- Create: `server/tests/fixtures/site/download.html`
- Create: `server/tests/test_crawler_integration.py`
- Modify: `server/Dockerfile`（安装 chromium）

**Interfaces:**
- Consumes: `app.crawl.PlaywrightCrawler`、`DomainRateLimiter`。
- Produces：`@pytest.mark.integration` 测试，验证正文/链接/截图与 robots 行为。

- [ ] **Step 1: 写站点与测试**

`server/tests/fixtures/site/index.html`：

```html
<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Demo App 官网</title></head>
<body>
  <h1>Demo App</h1>
  <p>最新版本 2.3.4，支持 Windows 64 位。</p>
  <a href="/download.html">下载最新版本</a>
  <a href="/about.html">关于我们</a>
</body>
</html>
```

`server/tests/fixtures/site/download.html`：

```html
<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>下载 Demo App</title></head>
<body>
  <h2>Windows x64 安装包</h2>
  <a href="/files/demo-2.3.4-x64.exe">Download for Windows x64</a>
</body>
</html>
```

`server/tests/test_crawler_integration.py`：

```python
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.crawl import DomainRateLimiter, PlaywrightCrawler

SITE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture()
def server():
    handler = partial(SimpleHTTPRequestHandler, directory=str(SITE))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.mark.integration
def test_playwright_extracts_text_links_and_screenshot(server, tmp_path):
    pytest.importorskip("playwright")
    crawler = PlaywrightCrawler(DomainRateLimiter(0.0), tmp_path)
    page = crawler.fetch(f"{server}/index.html")
    assert "最新版本 2.3.4" in page.text
    assert any("下载最新版本" in link.text for link in page.links)
    assert page.screenshot_path and Path(page.screenshot_path).exists()


@pytest.mark.integration
def test_robots_disallow_blocks_fetch(server, tmp_path, monkeypatch):
    robots = tmp_path / "robots.txt"
    robots.write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    # 用同目录的临时站点验证 robots 拒绝
    import shutil

    shutil.copy(SITE / "index.html", tmp_path / "index.html")
    shutil.copy(robots, tmp_path / "robots.txt")
    handler = partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        crawler = PlaywrightCrawler(DomainRateLimiter(0.0), tmp_path / "shots")
        with pytest.raises(PermissionError):
            crawler.fetch(f"http://127.0.0.1:{httpd.server_port}/index.html")
    finally:
        httpd.shutdown()
```

- [ ] **Step 2: Dockerfile 安装 Chromium**

在 `server/Dockerfile` 的 `RUN pip install --no-cache-dir .` 之后增加：

```dockerfile
RUN pip install --no-cache-dir playwright && playwright install --with-deps chromium
```

- [ ] **Step 3: 运行**

Run（workdir `server`）：`.venv\Scripts\pip install playwright; .venv\Scripts\playwright install chromium`
Run（workdir `server`）：`.venv\Scripts\python -m pytest tests/test_crawler_integration.py -v -m integration`
Expected: 2 passed

- [ ] **Step 4: Commit**

```bash
git add server/tests/fixtures server/tests/test_crawler_integration.py server/Dockerfile && git commit -m "test(server): playwright crawler integration against local fixture site"
```

---

### Task 4: 客户端目录拉取重试（2 次退避）

**Files:**
- Modify: `client/src-tauri/src/catalog/mod.rs`

**Interfaces:**
- Produces: `async fn get_bytes(client, url) -> Result<Vec<u8>, CatalogError>`（3 次尝试，退避 300ms/600ms/1200ms），`fetch_catalog` 改用它。

- [ ] **Step 1: 实现重试辅助**

在 `catalog/mod.rs` 中新增：

```rust
async fn get_bytes(client: &reqwest::Client, url: &str) -> Result<Vec<u8>, CatalogError> {
    let mut last = String::new();
    for attempt in 0u32..3 {
        match client.get(url).send().await {
            Ok(response) => match response.error_for_status() {
                Ok(response) => match response.bytes().await {
                    Ok(bytes) => return Ok(bytes.to_vec()),
                    Err(err) => last = err.to_string(),
                },
                Err(err) => last = err.to_string(),
            },
            Err(err) => last = err.to_string(),
        }
        tokio::time::sleep(std::time::Duration::from_millis(300 * 2u64.pow(attempt))).await;
    }
    Err(CatalogError::Network(last))
}
```

把 `fetch_catalog` 中两处 `client.get(...).send().await...bytes().await...` 链式调用替换为：

```rust
    let bytes = get_bytes(&client, &format!("{base}/index.json")).await?;
    let index_value: Value = serde_json::from_slice(&bytes)?;
```

```rust
        let bytes = get_bytes(&client, &format!("{base}/{name}")).await?;
        let value: Value = serde_json::from_slice(&bytes)?;
```

- [ ] **Step 2: 写测试**

在 `client/src-tauri/tests/catalog_test.rs` 增加：服务端第一次返回 500、第二次返回正常 index 时仍成功（统计请求次数需共享 `AtomicUsize`）。

```rust
#[tokio::test]
async fn retries_transient_server_errors() {
    use std::sync::atomic::{AtomicUsize, Ordering};

    let dir = fixture_dir();
    let index = std::fs::read(dir.join("index.json")).unwrap();
    let shards: Vec<(String, Vec<u8>)> = std::fs::read_dir(&dir).unwrap().flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with("shard-"))
        .map(|e| (e.file_name().to_string_lossy().to_string(), std::fs::read(e.path()).unwrap()))
        .collect();
    let hits = Arc::new(AtomicUsize::new(0));
    let server = Arc::new(Server::http("127.0.0.1:0").unwrap());
    let port = server.server_addr().to_ip().unwrap().port();
    let handle = Arc::clone(&server);
    let hits_clone = Arc::clone(&hits);
    let shards_clone = shards.clone();
    std::thread::spawn(move || {
        for request in handle.incoming_requests() {
            let path = request.url().trim_start_matches('/').to_string();
            if path == "index.json" {
                let count = hits_clone.fetch_add(1, Ordering::SeqCst);
                if count == 0 {
                    let _ = request.respond(Response::empty(500));
                    continue;
                }
                let header = Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]).unwrap();
                let _ = request.respond(Response::new(200.into(), vec![header], Cursor::new(index.clone()), Some(index.len()), None));
                continue;
            }
            if let Some((_, data)) = shards_clone.iter().find(|(n, _)| n == &path) {
                let header = Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]).unwrap();
                let _ = request.respond(Response::new(200.into(), vec![header], Cursor::new(data.clone()), Some(data.len()), None));
            } else {
                let _ = request.respond(Response::empty(404));
            }
        }
    });
    let cache = tempfile::tempdir().unwrap();
    let catalog = fetch_catalog(&format!("http://127.0.0.1:{port}"), &test_keyring(), cache.path()).await.unwrap();
    assert!(catalog.entries.len() >= 2);
    assert_eq!(hits.load(Ordering::SeqCst), 2);
}
```

- [ ] **Step 3: 运行**

Run（workdir `client/src-tauri`）：`cargo test --test catalog_test`
Expected: 4 passed

- [ ] **Step 4: Commit**

```bash
git add client/src-tauri/src/catalog/mod.rs client/src-tauri/tests/catalog_test.rs && git commit -m "fix(client): retry transient catalog fetch errors with backoff"
```

---

### Task 5: 服务端证据保留清理（30 天）

**Files:**
- Create: `server/app/maintenance.py`
- Create: `server/tests/test_maintenance.py`
- Modify: `server/app/worker.py`（每次发布后调用）

**Interfaces:**
- Produces: `purge_evidence(session, evidence_dir: Path, now: datetime, retention_days: int = 30) -> int`。

- [ ] **Step 1: 写失败测试**

`server/tests/test_maintenance.py`：

```python
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import init_db
from app.maintenance import purge_evidence
from app.models import EvidenceRow, JobRow


def test_purges_old_rows_and_files(tmp_path):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    session = Session(engine)
    job = JobRow(type="discover_site", key="demo/app", status="done")
    session.add(job)
    session.commit()
    old_file = tmp_path / "old.html"
    new_file = tmp_path / "new.html"
    old_file.write_text("old", encoding="utf-8")
    new_file.write_text("new", encoding="utf-8")
    now = datetime(2026, 11, 18, tzinfo=timezone.utc)
    session.add(EvidenceRow(job_id=job.id, key="demo/app", kind="html",
                            url="https://demo.com/", sha256="0" * 64,
                            path=str(old_file),
                            created_at=now - timedelta(days=31)))
    session.add(EvidenceRow(job_id=job.id, key="demo/app", kind="html",
                            url="https://demo.com/", sha256="1" * 64,
                            path=str(new_file),
                            created_at=now - timedelta(days=1)))
    session.commit()

    assert purge_evidence(session, tmp_path, now, 30) == 1
    assert not old_file.exists()
    assert new_file.exists()
    assert session.query(EvidenceRow).count() == 1
```

- [ ] **Step 2: 运行确认失败**

Run（workdir `server`）：`.venv\Scripts\python -m pytest tests/test_maintenance.py -v`
Expected: FAIL（`ModuleNotFoundError: app.maintenance`）

- [ ] **Step 3: 实现**

`server/app/maintenance.py`：

```python
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EvidenceRow


def purge_evidence(
    session: Session, evidence_dir: Path, now: datetime, retention_days: int = 30
) -> int:
    cutoff = now - timedelta(days=retention_days)
    rows = session.scalars(
        select(EvidenceRow).where(EvidenceRow.created_at < cutoff)
    ).all()
    for row in rows:
        try:
            Path(row.path).unlink(missing_ok=True)
        except OSError:
            pass
        session.delete(row)
    session.commit()
    return len(rows)
```

在 `server/app/worker.py` 的 `main()` 循环中，每完成 20 个任务调用一次：

```python
    from datetime import datetime, timezone
    from pathlib import Path

    from app.maintenance import purge_evidence

    processed = 0
    while True:
        with factory() as session:
            job = claim(session, worker_id)
            if job is None:
                time.sleep(3)
                continue
            handle_job(session, job, deps)
            processed += 1
            if processed % 20 == 0:
                purge_evidence(session, Path(settings.evidence_dir), datetime.now(timezone.utc))
```

- [ ] **Step 4: 验证**

Run（workdir `server`）：`.venv\Scripts\python -m pytest tests/test_maintenance.py -v`
Expected: 1 passed
Run（workdir `server`）：`.venv\Scripts\python -m pytest -v -m "not integration"`
Expected: 全部通过

- [ ] **Step 5: Commit**

```bash
git add server/app/maintenance.py server/tests/test_maintenance.py server/app/worker.py && git commit -m "feat(server): purge evidence older than 30 days"
```

---

### Task 6: CI 集成门禁与发布流水线

**Files:**
- Modify: `.github/workflows/client.yml`
- Modify: `.github/workflows/server.yml`
- Create: `.github/workflows/release.yml`

**Interfaces:**
- Produces：PR 上跑客户端集成测试（忽略用例 + 夹具脚本）；tag `v*` 触发客户端 NSIS 构建与服务端镜像推送。

- [ ] **Step 1: PR 门禁**

在 `.github/workflows/client.yml` 末尾追加：

```yaml
      - name: e2e fixture
        if: runner.os == 'Windows'
        run: |
          python -m venv .venv-server
          .venv-server\Scripts\pip install -e "..\server[dev]"
          .venv-server\Scripts\python ..\scripts\make_e2e_fixture.py
          cargo test --manifest-path src-tauri/Cargo.toml --test e2e_local_test -- --ignored
```

在 `.github/workflows/server.yml` 的 `pytest` 步骤保持 `-m "not integration"`；新增一个独立 job：

```yaml
  integration:
    runs-on: ubuntu-latest
    if: github.event_name == 'pull_request'
    defaults:
      run:
        working-directory: server
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install -e ".[dev]"
      - run: python -m playwright install --with-deps chromium
      - run: pytest -v -m integration
```

- [ ] **Step 2: 发布流水线**

`.github/workflows/release.yml`：

```yaml
name: release
on:
  push:
    tags: ["v*"]

jobs:
  client:
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: "22"
      - uses: dtolnay/rust-toolchain@stable
      - run: npm ci
        working-directory: client
      - run: npm run tauri build
        working-directory: client
      - uses: actions/upload-artifact@v4
        with:
          name: winapp-updater-nsis
          path: client/src-tauri/target/release/bundle/nsis/*.exe

  server:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      packages: write
    steps:
      - uses: actions/checkout@v4
      - uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
      - uses: docker/build-push-action@v6
        with:
          context: .
          file: server/Dockerfile
          push: true
          tags: ghcr.io/${{ github.repository }}/server:${{ github.ref_name }}
```

- [ ] **Step 3: 验证 YAML**

Run（repo 根）：`docker compose -f deploy/docker-compose.yml config`
Expected: 配置解析成功
手工检查 GitHub Actions 语法（缩进/触发器）后提交。

- [ ] **Step 4: Commit**

```bash
git add .github/workflows && git commit -m "ci: integration gate, e2e fixture, and tag-based release"
```

---

### Task 7: 运维手册与发布检查表

**Files:**
- Create: `docs/运维手册.md`
- Create: `docs/发布检查表.md`

**Interfaces:**
- Produces：可照做的部署/密钥轮换/发布/回滚/故障处理文档。

- [ ] **Step 1: 写运维手册**

`docs/运维手册.md`：

````markdown
# 服务端运维手册

## 1. 首次部署

1. 生成签名密钥（离线机器执行）：
   ```powershell
   server\.venv\Scripts\python scripts\gen_keys.py --out D:\secure\keys --key-id 2026-11
   ```
2. 让镜像包含种子与覆盖文件（在 `server/Dockerfile` 的 `COPY app ./app` 之后追加）：
   ```dockerfile
   COPY seeds ./seeds
   COPY overrides ./overrides
   ```
2. 生成客户端受信清单（把测试公钥文件替换为线上公钥文件，并覆盖仓库内文件）：
   ```powershell
   server\.venv\Scripts\python scripts\gen_client_keyring.py --public-file D:\secure\keys\public.b64 --key-id 2026-11 --out client\src-tauri\keys.dev.json
   ```
   随后重新执行 `npm run tauri build`，安装包内置该公钥。`keys.dev.json` 仅含公钥，可提交。
3. 配置 `deploy/.env`（参考 `deploy/.env.example`），填入 `SIGNING_KEY_B64`（私钥 base64）、LLM 与搜索 Key。
4. 导入种子与覆盖：
   ```powershell
   docker compose -f deploy/docker-compose.yml run --rm api python -c "from app.db import make_engine, session_factory, init_db; from app.seed_loader import load_seeds, apply_overrides; from pathlib import Path; e=make_engine(__import__('os').environ['DATABASE_URL']); init_db(e); s=session_factory(e)(); print(load_seeds(s, Path('seeds')), apply_overrides(s, Path('overrides')))"
   ```
5. 启动：`docker compose -f deploy/docker-compose.yml up -d`
6. 发布首版目录：`curl -X POST -H "X-Admin-Token: <token>" http://localhost:8000/api/publish`
7. 冒烟：`server\.venv\Scripts\python scripts\smoke_catalog.py http://localhost:8080/current`

## 2. 日常巡检

- `GET /api/apps?status=stale` 查看过期条目。
- `GET /api/jobs?status=queued` 查看积压；`fail_streak` 增长的应用优先处理。
- 发布历史：`GET /api/publish/runs`；目录新鲜度 > 36h 触发告警。

## 3. 人工纠正

```bash
curl -X PUT -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"patch":{"official_site":"https://example.com/","download":{"type":"landing","signature_required":true}},"note":"官方直链失效"}' \
  http://localhost:8000/api/apps/google/chrome/override
curl -X POST -H "X-Admin-Token: $TOKEN" http://localhost:8000/api/publish
```

## 4. 回滚

1. `GET /api/publish/runs` 找到目标 `catalog_version`。
2. 本地存储：把 `build/public/releases/<version>` 复制到 `build/public/current`；S3：将 `current/` 前缀替换为该版本对象集合。
3. 冒烟后再观察客户端横幅与错误率。

## 5. 密钥轮换

1. 生成新密钥，`key_id = 2027-05`。
2. 服务端同时保留两把私钥，先以旧 key 发布；客户端版本内置两把公钥后，切换 `SIGNING_KEY_ID` 为新 key 发布。
3. 至少保留旧 key 两个客户端版本周期；期间监控验签失败指标。

## 6. 故障处理

| 现象 | 排查 |
|---|---|
| 目录 36h 未更新 | scheduler 容器存活、`apps.next_run_at`、worker 队列 |
| 大量 `gate G4` | 官方站点改版；查看证据快照与 LLM 输出，必要时人工覆盖 |
| 大量 `gate G6` | 版本抖动；检查页面是否含多版本号，调整提示词或人工固定 |
| 客户端提示验签失败 | key_id 不匹配/时钟；核对公钥清单与 `generated_at` |
| 下载 403 | 官方防盗链；降级 landing，必要时人工指定直链 |
````

- [ ] **Step 2: 写发布检查表**

`docs/发布检查表.md`：

```markdown
# 发布检查表

## 服务端
- [ ] `pytest -m "not integration"` 全绿；`ruff check` 无告警。
- [ ] `docker compose config` 通过；镜像构建成功。
- [ ] 备份 Postgres；确认私钥可读且不入库。
- [ ] `POST /api/publish` 后 `index.json` 签名可验证、统计正确。
- [ ] `publish_runs` 记录存在；回滚路径演练过。

## 客户端
- [ ] `cargo fmt --check`、`cargo clippy -D warnings`、`cargo test` 全绿。
- [ ] `npm run build`、`npm run tauri build` 成功；NSIS per-user 安装验证。
- [ ] 内置公钥与 `key_id` 匹配当前目录签名。
- [ ] 验收清单（`docs/验收清单.md`）全部勾选，记录环境与版本。
- [ ] 安装包哈希记录到发布说明。

## 目录质量
- [ ] 抽查 10 个应用：官网域名正确、下载链接有效、版本不落后。
- [ ] 黑名单命中数为 0；stale 条目有处理计划。
```

- [ ] **Step 3: Commit**

```bash
git add docs/运维手册.md docs/发布检查表.md && git commit -m "docs: operations runbook and release checklist"
```

---

### Task 8: 虚机验收与收尾

**Files:**
- Create: `docs/验收记录.md`

**Interfaces:**
- Produces：一次真实的 Win10/Win11 x64 验收记录，附带缺陷清单与结论。

- [ ] **Step 1: 准备环境**

1. 干净 Win10 1809 与 Win11 VM 各一台（无 WebView2 的一台用于验证引导）。
2. 服务端在本机 docker compose 启动，静态目录可访问；目录含至少 10 个可直链应用。
3. 客户端使用 `npm run tauri build` 产物安装。

- [ ] **Step 2: 执行验收**

按 `docs/验收清单.md` 逐项执行，记录：系统版本、目录 `generated_at`、每项结果、截图路径、缺陷编号。

`docs/验收记录.md` 模板：

```markdown
# 客户端验收记录

| 项 | 内容 |
|---|---|
| 日期 | 2026-11-?? |
| 客户端版本 | 0.1.0 |
| 目录版本 | <generated_at> |
| 系统 | Windows 10 1809 x64 / Windows 11 x64 |

## 结果

| 验收项 | 结果 | 备注 |
|---|---|---|
| 扫描：注册表应用 | 通过 | 共识别 N 个 |
| 扫描：便携版 | 通过 | |
| 系统组件误报 | 通过 | 误报 M 个（<5%） |
| 断网使用缓存 | 通过 | 横幅显示缓存时间 |
| 篡改配置被拒 | 通过 | 提示验签失败 |
| 哈希/签名失败拒绝 | 通过 | 文件已删除 |
| UAC 取消 | 通过 | 保持可更新 |
| 安装后复扫 | 通过 | 版本已更新 |
| 跳过版本 | 通过 | |
| per-user 安装/卸载 | 通过 | |

## 缺陷
| 编号 | 描述 | 严重度 | 状态 |
|---|---|---|---|

## 结论
通过 / 有条件通过 / 不通过
```

- [ ] **Step 3: 修复发现的问题**

每个缺陷单独提交，提交信息格式 `fix(client): <现象>` / `fix(server): <现象>`；修复后重跑 `cargo test`、`pytest` 与对应验收项。

- [ ] **Step 4: 最终验证与提交**

Run（workdir `server`）：`.venv\Scripts\ruff check app tests ..\scripts; .venv\Scripts\python -m pytest -v -m "not integration"`
Run（workdir `client/src-tauri`）：`cargo fmt --check; cargo clippy -- -D warnings; cargo test`
Run（workdir `client`）：`npm run build`
Expected: 全部通过

```bash
git add docs/验收记录.md && git commit -m "docs: vm acceptance record"
```

---

## 计划完成标准（Plan 4 / 项目 DoD）

1. `scripts/make_e2e_fixture.py` + `e2e_local_test` 在 CI 通过；真实 Playwright 抓取测试通过。
2. 目录拉取具备重试与退避；证据 30 天清理有测试。
3. PR 门禁包含客户端集成测试与服务端集成测试；tag 发布产出 NSIS 与镜像。
4. 运维手册覆盖部署、巡检、人工纠正、回滚、轮换、故障处理；发布检查表可照做。
5. 两台干净虚机按验收清单通过，记录归档；无绕过校验的入口，无静默安装。
