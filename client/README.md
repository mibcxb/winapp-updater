# winapp-updater 客户端

Windows 桌面客户端：扫描本机已安装的第三方应用，与签名目录比对后提示可更新项，校验安装包后交互启动安装器。

## 环境要求

- Node.js / npm
- Rust（stable 工具链）
- Tauri 2 的 Windows 构建依赖（WebView2、MSVC 工具链）
- 目标系统：Win10 1809+ / Win11 x64，需 WebView2 运行时

## 开发与构建

在 `client` 目录执行：

```powershell
npm install
npm run dev        # 仅启动前端开发服务器
npm run tauri dev  # 启动完整桌面应用
npm run build      # 构建前端静态产物
npm run tauri build
```

`npm run tauri build` 产出 NSIS per-user 安装包，位于 `client/src-tauri/target/release/bundle/nsis/`。

## Rust 检查

在 `client/src-tauri` 目录执行：

```powershell
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```

## 安全模型

- 目录经 Ed25519 签名校验，校验失败不加载。
- 网络请求仅允许 HTTPS 且限定主机白名单。
- 下载后依次校验文件大小、SHA-256 与 Authenticode 数字签名；任一失败即删除文件。
- 不静默安装：始终交互启动安装器（含 UAC 提示），由用户确认。

## 本地数据与日志

- 数据目录：`%LOCALAPPDATA%\winapp-updater\`
- 日志目录：`%LOCALAPPDATA%\winapp-updater\logs\`（按天滚动，文件名 `client.log`）

## 验收

手工验收项见 [`docs/验收清单.md`](../docs/验收清单.md)。
