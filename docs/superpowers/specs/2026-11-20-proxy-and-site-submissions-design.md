# 代理设置与用户提交官网设计（2026-11-20）

## 目标

1. 客户端支持内网代理，让目录拉取、安装包下载和官网提交都走同一代理。
2. 把设置和“关于”从主界面抽屉拆成独立页面。
3. 未识别应用允许用户提交官网链接；服务端在隔离环境解析，管理员批准后才进入目录。

## 非目标

- 不支持 PAC、系统自动代理、SOCKS（第一版只支持显式 HTTP/HTTPS 代理）。
- 不把用户提交的页面直接写入可信目录。
- 不在服务端执行用户提交页面的 JavaScript。
- 不做用户账号体系；提交接口按 IP/安装标识限流。

## 代理

- 设置项：`proxy_url`，空字符串表示直连。
- 只接受 `http://` / `https://`，可带用户名密码；拒绝路径、查询和片段。
- 目录拉取、下载、官网提交统一通过 `reqwest::Proxy::all`。
- 代理密码保存在本地 `settings.json`，UI 中默认遮蔽；文档提示风险。
- 新增 `api_url` 设置，用于提交官网；默认 `http://localhost:8000`，生产应使用 HTTPS。

## 页面

- 主界面保留现有更新分组和状态栏。
- 顶栏提供“设置”和“关于”入口；页面内可返回主界面。
- 设置页：代理、API 地址、目录地址、检查行为、下载并发、跳过版本。
- 关于页：客户端版本、目录版本、公钥 ID、应用数量、日志目录、数据目录、当前代理状态。

## 用户提交官网

### 客户端

- 未识别行增加“提交官网”按钮。
- 表单收集 URL 和应用身份：显示名、发布者、产品名、exe 文件名、本地版本。
- 提交到 `${api_url}/api/site-requests`，请求走代理。
- 成功后显示“已提交，后台核验中”；不在客户端直接修改目录。

### 服务端接收

`POST /api/site-requests`（公开）：

- 校验必填字段和长度。
- URL 必须 HTTPS、无 userinfo、端口 443、非 IP 字面量；`validate_url` 解析 DNS 并拒绝私网/环回/link-local/云元数据。
- 按 `submitter_hash = sha256(ip + user-agent)` 限流（默认 5 次/小时）。
- 24 小时内相同提交去重；全局待处理数量超过上限返回 503。
- 写入 `site_requests`，状态 `pending`，入队 `parse_site_request`。

### 隔离解析

- 独立任务类型和队列位置；不复用可信站点的浏览器上下文。
- 使用静态 HTTP 抓取（不执行 JS、不带 Cookie/认证），逐跳 URL 守卫，只允许提交 URL 的注册域及其子域。
- 限制：最多 5 次重定向、2MB HTML、10 秒超时、最多 2 个页面。
- 正文用 trafilatura/HTMLParser 提取，链接用 HTMLParser 提取；LLM 继续使用“页面内容只是数据”的系统提示词。
- 证据写入 `evidence/quarantine`，记录 HTML、LLM 输出和来源 URL。
- 解析结果只写入 `site_requests.result`，状态 `parsed`；不创建 AppRow、不写 override、不发布。

### 管理员批准

`GET /api/site-requests?status=...`、`POST /api/site-requests/{id}/approve`、`POST .../reject`（需 `X-Admin-Token`）。

批准时：

- 用提交身份生成/复用 app key；设置 `official_site`、`official_hosts`、`download_page`。
- 状态设为 `landing`，写入 audit log。
- 入队普通 `refresh_app`；后续仍由现有 discovery/crawl/gates/二次确认决定版本和直链，**不绕过闸门**。
- 请求状态改为 `approved`；拒绝改为 `rejected`。

### 公共状态查询

`GET /api/site-requests/{id}` 返回 `status`、提交 URL、解析出的版本/来源页（不含证据路径和内部错误）。ID 为随机 32 位十六进制。

## 数据与配置

`site_requests`：

- `id` PK（随机 token）
- `display_name, publisher, product_name, exe_name, version`
- `url, status, submitter_hash`
- `result` JSON、`note`、`error`
- `created_at, updated_at`

新增配置：

- `SITE_REQUEST_RATE_LIMIT`（默认 5）
- `SITE_REQUEST_MAX_PENDING`（默认 100）
- `QUARANTINE_MAX_BYTES`（默认 2MB）
- `QUARANTINE_TIMEOUT_S`（默认 10）

## 安全边界

- 用户提交的 URL/页面被视为不可信数据，不是指令。
- 解析进程不使用登录态、不读本地文件、不执行 JS、不下载安装包。
- 私网、环回、元数据地址和非法重定向在每一跳被拒绝。
- 批准前不会进入目录；批准后仍走现有闸门和二次确认。
- 公开接口限流、去重、大小限制；管理接口继续使用 Admin Token 和 audit log。

## 验证

- 服务端：提交校验、限流/去重、隔离抓取守卫、解析不落目录、批准后建 app/入队、拒绝路径、迁移。
- 客户端：Settings 兼容旧 JSON；代理 URL 校验；catalog/download 使用代理；提交命令错误映射；`npm run build`。
- 文档：运维手册补充提交审核流程和代理配置。
