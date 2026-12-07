# 应用图标显示（混合方案）设计

## 目标

把客户端当前的首字母占位头像替换为真实应用图标：

1. 已安装应用优先从本机 EXE / 安装目录提取 Windows 图标。
2. 提取失败或浏览目录中没有本机文件时，从应用官网获取 favicon。
3. 两者都不可用时，保留现有首字母头像。

## 非目标

- 不做服务端图标抓取、签名目录字段扩展或图标 CDN。
- 不支持用户自定义图标。
- 不追求 256px 高清图标；列表显示 40–48px，浏览卡片 34px。

## 方案

### 1. 本地图标提取

新增 Rust 模块 `client/src-tauri/src/icons.rs`：

- 输入本地路径：优先 EXE；没有 EXE 时使用安装目录。
- 安装目录内解析 EXE：
  1. 文件名与显示名称最接近的 EXE；
  2. 否则选目录下体积最大的 EXE；
  3. 跳过 `unins*`、`update*`、`crash*` 等辅助程序。
- Windows API：`SHGetFileInfoW(SHGFI_ICON | SHGFI_LARGEICON)` 获取 `HICON`，再用 GDI 转 RGBA，最后编码为 PNG。
- 输出 48×48 PNG，供前端显示。
- 失败时返回 `None`，交由网络兜底。

### 2. 网络图标兜底

在同一模块中实现 `fetch_site_icon(site_url, proxy_url)`：

- 只允许 `https://` 官网地址。
- 依次尝试：
  1. `https://<host>/favicon.ico`
  2. `https://<host>/apple-touch-icon.png`
- 限制响应 2 MB、超时 8 秒、只接受图片内容。
- 使用 `image` 解码，缩放到 64×64，重新编码为 PNG（拒绝 SVG，避免脚本内容）。
- 支持现有代理设置。

### 3. Tauri 命令与前端

新增命令：

```text
get_app_icon({ path?: string, site?: string }) -> string | null
```

返回 `data:image/png;base64,...`。

前端新增 `AppIcon.svelte`：

- 属性：`name`、`path`、`site`、`size`。
- 挂载时调用命令；组件级 Promise 缓存避免重复调用。
- 成功显示 `<img>`；失败或加载中显示首字母头像。
- `alt=""`，图标仅作装饰，名称仍由旁边文字提供。

接入位置：

- 可更新 / 已是最新 / 已跳过：`UpdatableItem` 新增 `icon_path` 字段，来源为 `exe_path` 或 `install_path`。
- 未识别：`local.exe_path` 或 `local.install_path`。
- 浏览目录：`entry.official_site`（纯网络图标）。

### 4. 缓存

- 本地图标：`%LOCALAPPDATA%\winapp-updater\icons\local-<hash>.png`，hash 包含路径、文件大小和修改时间。
- 网络图标：`icons\site-<sha256(host)>.png`，30 天有效；失败结果内存缓存 24 小时，避免反复请求。
- 缓存读取失败时静默回退到重新提取/下载。

### 5. 依赖

- `windows-sys`：Shell / GDI / Windows 基础 API。
- `image`（仅启用 png / ico / jpeg 解码与 png 编码）：网络图标解码、缩放、编码。

## 风险

- 部分应用只注册了卸载信息，没有可执行文件路径：回退官网 favicon 或字母。
- 部分官网没有 favicon 或返回 HTML：按失败处理，不显示破图。
- 图标提取涉及 unsafe Windows API：封装在单一模块，失败返回 `None`，不影响扫描主流程。

## 验收

- 客户端列表中已安装应用显示真实图标（至少 7-Zip、Chrome、Edge、Git 等）。
- 未识别应用同样显示本机图标。
- 浏览页能显示多数官网 favicon；失败项仍显示字母。
- 图标加载不阻塞扫描、不产生未处理异常。
- `cargo test` / `cargo clippy` / `npm run check` / `npm run build` 通过。
