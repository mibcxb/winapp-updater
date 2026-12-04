# 管理后台设计（2026-12-04）

## 1. 背景与目标

当前服务端只有一组 JSON 管理 API，全部使用 `X-Admin-Token` 请求头鉴权，没有页面、登录、会话或 CSRF 防护；配置来自 `deploy/.env`，修改后需要重启容器。日常查看收录、处理用户提交、清理证据、触发发布只能靠 curl、1Panel 或终端。

本设计增加一个**单管理员 Web 控制台**，并补齐 AI 分析官网与运行参数管理。

### 目标

1. 一个浏览器可用的管理台，覆盖收录查看、应用详情、覆盖规则、任务与证据、用户提交、发布记录、维护、运行设置、审计。
2. 对指定应用或任意 URL 触发 AI 分析，先展示预览（版本、下载地址、置信度、证据），管理员确认后才写入应用/覆盖并发布。
3. 运行参数（LLM、Search、阈值、并发、限流、保留期等）可在后台修改，密钥加密保存，对新任务生效，不必重启容器。
4. 不把 `ADMIN_TOKEN` 放进浏览器；后台使用独立管理员密码和 HttpOnly 会话。
5. 不引入新的常驻服务；管理台由现有 API 容器提供，仍然只部署一个 API 实例。

### 非目标（v1）

- 多用户、角色、权限分级。
- 从后台修改签名私钥、数据库地址、存储根目录、`ADMIN_TOKEN` 等基础设施配置。
- 任意 SQL/表编辑器。
- 实时日志流、WebSocket。
- CDN / 1Panel 反代缓存清理（当前反代未启用 `proxy_cache`，留作后续）。
- 自动修改服务器 `.env` 或重启容器。

## 2. 约束

- 部署在 1Panel + Docker Compose 上，用户不使用 SSH，日常通过 1Panel 浏览器终端和文件管理器操作。
- 服务端：FastAPI + SQLAlchemy + Postgres；静态目录与 API 分容器，分别绑定 `127.0.0.1:8080` / `127.0.0.1:8000`。
- 前端：项目已有 SvelteKit 客户端，复用同一套 Node/Svelte 工具链。
- 管理台通过 1Panel OpenResty 暴露在 `https://apps.mibcxb.org/management/`，与目录/API 同域。
- 生产管理员只有一人，但后台接口仍必须假设公网可达。

## 3. 方案选择

考虑过三种形态：

- **A. FastAPI + Jinja2 + HTMX 服务端渲染**：改动最小，但表格筛选、证据预览、AI 结果对比等交互较弱。
- **B. 内嵌 SvelteKit 管理台（选用）**：新建 `management/` 静态站，构建进 API 镜像，挂载在 `/management`；API 增加 `/management/api/*` 与登录会话。复用现有 Svelte 工具链，交互能力足够，仍然是一个容器、一个域名。
- **C. 现成管理框架（SQLAdmin / FastAPI-Amis-Admin）**：CRUD 出得最快，但直接改库会绕过发布、签名、审计等不变量；AI 分析、发布、维护仍需自研，不采用。

选择 B。管理台与 API 同源，避免 CORS 和跨站 Cookie；管理台静态资源由 FastAPI 的 `StaticFiles` 提供，SPA 路由回退到 `index.html`。

## 4. 总体架构

```
浏览器
  │  https://apps.mibcxb.org/management/
  ▼
1Panel OpenResty
  ├─ /management/      → 127.0.0.1:8000/management/   （管理台 SPA + /management/api）
  ├─ /current/    → 127.0.0.1:8080/current/ （签名目录，公开）
  └─ /winapp-api/ → 127.0.0.1:8000/         （公开 API，token 鉴权）
        │
        ▼
FastAPI 容器
  ├─ /management        静态 SPA（构建产物）
  ├─ /management/api    会话鉴权 + 管理接口
  ├─ /api          现有公开/自动化 API（X-Admin-Token）
  └─ /healthz
        │
        ├─ Postgres：apps / releases / jobs / evidence / overrides /
        │            site_requests / publish_runs / audit_log /
        │            runtime_settings / analysis_runs
        │
        ├─ worker 容器：领取任务，读取 runtime_settings，执行抓取/LLM/分析
        └─ scheduler 容器：按 TTL 入队，读取 runtime_settings
```

管理台 SPA 的 API 基址固定为 `/management/api`。管理接口只挂在 `/management/api`，不会通过 `/winapp-api` 暴露。

## 5. 认证与安全

### 5.1 环境变量

新增：

- `MANAGEMENT_UI_PASSWORD_HASH`：管理员密码的 scrypt 哈希，格式 `scrypt$n$r$p$salt_b64$hash_b64`。
- `SESSION_SECRET`：会话签名密钥，至少 32 字节随机值。
- `CONFIG_SECRET`：运行配置中密钥字段的加密密钥，至少 32 字节随机值。

保留：

- `ADMIN_TOKEN`：只给自动化/脚本使用，不进入浏览器。

如果 `MANAGEMENT_UI_PASSWORD_HASH` 或 `SESSION_SECRET` 为空，`/management` 返回 503，管理台不启用；公开 API 不受影响。

提供脚本 `scripts/hash_management_password.py` 生成密码哈希，文档说明如何写入 `deploy/.env` 并重启 API。

### 5.2 登录与会话

- `POST /management/api/login`：JSON `{password}`；用 `hashlib.scrypt` 校验，常数时间比较。
- 成功后设置 Cookie `winapp_management`：HttpOnly、Secure、SameSite=Lax、Path=`/management`、Max-Age 12h。
- Cookie 值为 HMAC-SHA256 签名的紧凑令牌，载荷 `{sub:"management", iat, exp, csrf}`；`SESSION_SECRET` 签名。
- `GET /management/api/session` 返回当前会话信息与 `csrf_token`；未登录返回 401。
- `POST /management/api/logout` 清除 Cookie。
- 登录失败按 IP 限流：5 次 / 5 分钟；连续失败锁定 5 分钟。单 API 实例用内存计数即可，多实例时改用数据库或 Redis（v1 不支持多实例，文档注明）。
- 所有状态变更请求必须带 `X-CSRF-Token`，值与会话载荷中的 `csrf` 一致。

### 5.3 其他防护

- 管理台响应加 CSP：`default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'`。
- `X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`。
- 登录、设置修改、采纳分析、发布、清理等操作写入 `audit_log`，actor 为 `management`。
- 所有密钥在 API 响应中脱敏，只返回末尾 4 位或 `configured: true`。
- 1Panel 只代理 `/management/` 到 API；可选在 1Panel 对该路径加 IP 白名单。

## 6. 运行配置

### 6.1 可配置字段

新增表 `runtime_settings`（单行，`id=1`）：

- `llm_base_url`、`llm_api_key`（加密）、`llm_model`、`llm_timeout_s`
- `search_provider`（`fake` / `bing`）、`search_api_key`（加密）
- `discovery_threshold`、`consecutive_hits_required`
- `max_jobs_per_minute`、`domain_rate_limit_s`
- `compute_download_hash`、`download_hash_max_bytes`、`trust_download_hash`
- `evidence_retention_days`
- `site_request_rate_limit`、`site_request_max_pending`
- `quarantine_max_bytes`、`quarantine_timeout_s`
- `version`（整数，每次更新 +1）、`updated_at`、`updated_by`

不可在后台修改：`database_url`、`signing_key_b64`、`signing_key_id`、`signing_key_path`、`storage_backend`、`storage_root`、`public_base_url`、`admin_token`、`management_ui_password_hash`、`session_secret`、`config_secret`、`evidence_dir`。

### 6.2 合并与生效

- 启动时若 `runtime_settings` 不存在，用当前 env 默认值插入一行，`version=0`。
- 读取时按“env 默认值 < 数据库覆盖值”合并；密钥字段解密后使用。
- worker 每轮循环查询 `version`；变化时重建 `Deps`（含 `PlaywrightCrawler`、`LlmClient`、`SearchProvider`、限流器），关闭旧 crawler。新任务立即使用新配置。
- scheduler 读取配置的字段很少（TTL 仍用代码默认）；如后续需要，也按 `version` 热加载。
- API 的发布/签名只使用 env 中的签名密钥，不受运行配置影响。

### 6.3 密钥加密

- 使用已依赖的 PyNaCl `SecretBox`。
- 密钥 = `hashlib.sha256(CONFIG_SECRET.encode()).digest()`。
- 数据库中保存 base64 密文；API 读取时解密，返回时脱敏。
- 更新时若密钥字段为空或 `__unchanged__`，保留原值；提供“清除”显式操作。

### 6.4 连接测试

- `POST /management/api/settings/test-llm`：用当前表单值发一个极短请求，返回 `{ok, latency_ms, error}`。
- `POST /management/api/settings/test-search`：用当前 Search 配置查一个固定词，返回结果数量或错误。
- 测试使用请求体中的临时值，不落库；密钥字段为空时用已保存值。

## 7. AI 分析官网

### 7.1 数据模型

新增表 `analysis_runs`：

- `id`（字符串，随机 32 hex）
- `target_type`：`app` / `url`
- `app_key`（可空）
- `url`（实际分析入口）
- `status`：`queued` / `running` / `parsed` / `saved` / `adopted` / `rejected` / `failed`
- `adopted_mode`：`publish` / `save` / `force` / `manual_verify`（可空）
- `result` JSON：版本、发布日期、下载地址、架构、类型、大小、置信度、来源页、证据引用、gate 预览、候选官网
- `error`（截断，保留最近一次；重试期间状态回到 `queued`）
- `job_id`
- `created_by`
- `created_at` / `updated_at`

### 7.2 流程

1. 管理员在应用详情点“AI 分析”，或在“分析”页输入 URL。
2. `POST /management/api/analyses` 创建记录并入队 `analyze_site`，key 为 `analysis/{id}`。
3. worker 处理：
   - `target_type=app`：取 `official_site`（没有则先用 `discover()` 搜索候选），使用 `PlaywrightCrawler`，限定在应用 `official_hosts`。
   - `target_type=url`：校验 URL，使用 `StaticCrawler`（不执行 JS、无 Cookie），限定在提交 URL 的注册域及子域。
   - 复用 `extract_release()`：抓首页 → 选下载页 → 提取版本/下载地址/置信度/证据。
   - 用 `evaluate()` 生成 gate 预览（不落库）。
   - 证据按 job 记录，结果写入 `analysis_runs.result`。
4. 管理台轮询 `GET /management/api/analyses/{id}`，展示预览与证据。
5. 管理员选择：
   - **采纳并发布**：gate 允许发布时，`upsert_release()` + `published=True` + `publish_catalog()`。
   - **仅保存**：写入未发布 release，供后续人工处理。
   - **强制采纳**：gate 不允许时，必须填写备注，写入并标记发布，写审计。
   - **忽略**：标记 `rejected`。
6. URL 分析没有对应应用时，“采纳”要求选择一个现有应用，或先创建应用（key、显示名、官网）。

### 7.3 AI 接入

- 复用现有 OpenAI 兼容客户端；后台配置 Base URL、API Key、Model。
- 支持 OpenAI、DeepSeek、Ollama、vLLM 等兼容端点。
- 没有配置 LLM 时，“AI 分析”按钮禁用并提示先去设置页。
- 没有配置 Search 时，只能分析已知官网，不能自动找官网。

### 7.4 安全边界

- 保留现有 grounded 校验：版本必须出现在证据引用中，下载地址必须出现在页面链接/文本中。
- 任意 URL 分析使用隔离抓取器，不执行 JS、不带 Cookie、限制大小和超时、只允许同注册域。
- 官网分析使用 Playwright，但仍受 `official_hosts` 和 URL 校验约束。
- 分析结果不自动发布；必须管理员确认。
- 对页面内容保持“不可信输入”假设，不把网页文本当指令执行。

## 8. 功能页面

### 8.1 登录

- 单密码输入；错误提示；登录后进入仪表盘。

### 8.2 仪表盘

- 卡片：应用总数、active/landing/stale/unresolved 数量、任务 queued/running/failed、最近发布时间、当前目录版本、证据数量与占用、分析进行中数量。
- 列表：最近 10 条任务、最近 5 次发布。
- 快捷操作：立即发布、新建分析、清理证据。

### 8.3 收录（应用）

- 表格：key、显示名、状态、官网、最近运行、失败次数、更新时间；搜索、状态筛选、分页。
- 详情：基础字段、官网/下载页、官方域、覆盖 patch（JSON 编辑器 + 校验）、release 历史、最近证据。
- 操作：刷新、回填哈希、AI 分析、编辑/删除覆盖、修改 status/tier（写入覆盖）、批量刷新。
- 删除应用为危险操作：二次确认 + 审计（v1 可先不做，留到后续）。

### 8.4 AI 分析

- 新建：选择应用或输入 URL；显示目标官网。
- 列表：状态、目标、创建时间、置信度。
- 详情：结果卡片、gate 预览、证据引用、截图/HTML 查看、采纳/仅保存/人工确认发布/强制采纳/忽略。
- 状态：`queued`、`running`、`parsed`、`saved`、`adopted`、`rejected`、`failed`；`adopted_mode` 区分 `publish` / `save` / `force` / `manual_verify`。

### 8.5 用户提交

- 列表：状态、显示名、URL、提交时间、结果。
- 详情：解析结果、错误；批准/拒绝并填写备注。

### 8.6 任务与证据

- 任务列表：类型、key、状态、尝试次数、错误；按状态/类型/key 筛选。
- 任务详情：证据列表；HTML/JSON/PNG 预览或下载（鉴权后提供，不暴露文件系统路径）。

### 8.7 发布

- 发布记录：版本、app 数、可更新数、签名 key、时间。
- 立即发布：可选 `force` 与备注；显示返回的版本号。
- 展示当前 `current/index.json` 的版本与签名 key。

### 8.8 维护

- 清理证据：保留最近 N 天 / 全部。
- 清理旧目录版本：保留 N 个（默认 5，不删除 current）。
- 清理任务历史：删除 N 天前的 done/failed 任务及其证据。
- 清理审计日志：删除 N 天前记录。
- 存储占用：releases、current、evidence 的大小与文件数。
- 反代缓存：v1 显示“未启用”，不提供按钮。

### 8.9 设置

- LLM：Base URL、API Key、Model、超时；测试连接。
- Search：Provider、API Key；测试搜索。
- 抓取/闸门：阈值、连续命中次数、限流、下载哈希、保留期、提交限制、隔离限制。
- 保存后提示“对新任务生效”；密钥字段显示“已配置/未配置”，不回显明文。

### 8.10 审计

- 列表：时间、actor、action、key、detail（已脱敏）；按 action/key 筛选。

## 9. API 清单（均在 `/management/api`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/login` | 登录 |
| POST | `/logout` | 退出 |
| GET | `/session` | 会话与 CSRF |
| GET | `/dashboard` | 仪表盘数据 |
| GET | `/apps` | 应用列表（q/status/page/size） |
| GET | `/apps/{key}` | 应用详情、覆盖、release、证据 |
| POST | `/apps` | 从分析结果创建应用 |
| POST | `/apps/{key}/refresh` | 入队刷新 |
| POST | `/apps/{key}/hash` | 回填哈希 |
| PUT | `/apps/{key}/override` | 写覆盖 |
| DELETE | `/apps/{key}/override` | 删覆盖 |
| PATCH | `/apps/{key}` | 改 status/tier（写覆盖） |
| POST | `/apps/batch` | 批量刷新/改状态 |
| GET | `/jobs` | 任务列表 |
| GET | `/jobs/{id}` | 任务详情 |
| GET | `/jobs/{id}/evidence` | 证据列表 |
| GET | `/evidence/{id}` | 证据内容（鉴权） |
| GET | `/site-requests` | 提交列表 |
| POST | `/site-requests/{id}/approve` | 批准 |
| POST | `/site-requests/{id}/reject` | 拒绝 |
| GET | `/publish/runs` | 发布记录 |
| POST | `/publish` | 立即发布（force/note） |
| GET | `/analyses` | 分析列表 |
| POST | `/analyses` | 新建分析 |
| GET | `/analyses/{id}` | 分析详情 |
| POST | `/analyses/{id}/adopt` | 采纳/仅保存/强制 |
| POST | `/analyses/{id}/reject` | 忽略 |
| GET | `/settings` | 读取配置（脱敏） |
| PUT | `/settings` | 更新配置 |
| POST | `/settings/test-llm` | 测试 LLM |
| POST | `/settings/test-search` | 测试搜索 |
| POST | `/maintenance/purge-evidence` | 清理证据 |
| POST | `/maintenance/prune-releases` | 清理旧版本 |
| POST | `/maintenance/purge-jobs` | 清理任务 |
| POST | `/maintenance/purge-audit` | 清理审计 |
| GET | `/maintenance/storage` | 存储统计 |
| GET | `/audit` | 审计列表 |

现有 `/api/*` 保持不变，继续服务客户端提交与自动化脚本。

## 10. 数据模型与迁移

新增：

- `runtime_settings`：单行 JSON + version + 时间戳。
- `analysis_runs`：如上。

Alembic 新迁移 `20261204_0002_management_console`：

- 建表、索引（`analysis_runs.status`、`analysis_runs.created_at`、`analysis_runs.app_key`）。
- 不回填业务数据。
- 启动时由 `settings.py` 的初始化逻辑插入默认 `runtime_settings` 行（幂等）。

现有 `AuditRow` 复用，增加 `actor="management"` 的记录。

## 11. 构建与部署

### 11.1 管理台前端

- 新建 `management/` SvelteKit 应用，`@sveltejs/adapter-static`，`fallback: 'index.html'`，`paths.base = '/management'`。
- 页面：login、dashboard、apps、apps/[key]、analyses、analyses/[id]、site-requests、jobs、jobs/[id]、publish、maintenance、settings、audit。
- 组件：表格、分页、状态徽章、JSON 编辑器、确认对话框、Toast。
- 样式：沿用客户端现有 CSS 变量/风格，不引入大型 UI 框架；图表用轻量 SVG/CSS。

### 11.2 API 容器

- `server/Dockerfile` 改为多阶段：
  - `node:22` 阶段构建 `management/`，产物 `management/build`。
  - Python 运行阶段复制到 `/srv/app/management_dist`。
- FastAPI 启动时挂载 `/management` 静态目录；`/management/{path:path}` 回退 `index.html`。
- 只有一个 API 容器，不新增服务。

### 11.3 1Panel 反向代理

在 `apps.mibcxb.org` 站点增加：

```nginx
location = /management { return 301 /management/; }

location ^~ /management/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_http_version 1.1;
    add_header Cache-Control "no-store";
}
```

`/management/` 不加缓存；`/current/` 保持现有静态代理。

### 11.4 部署步骤

1. 在 `.env` 增加 `MANAGEMENT_UI_PASSWORD_HASH`、`SESSION_SECRET`、`CONFIG_SECRET`；不打印值。
2. 重新构建 API 镜像；`init` 服务执行 Alembic 迁移。
3. 重启 API、worker、scheduler。
4. 在 1Panel 增加 `/management/` 反代。
5. 访问 `https://apps.mibcxb.org/management/`，登录，检查仪表盘。
6. 配置 LLM/Search，点“测试连接”。
7. 对一个应用跑 AI 分析，采纳并发布，验证目录签名。
8. 跑维护项，确认证据/旧版本清理。

### 11.5 回滚

- 管理台故障不影响公开目录/API；可先移除 1Panel `/management/` 反代。
- 数据库新增表可保留；回滚代码不需要删表。
- 若配置错误导致 worker 异常，清空 `runtime_settings` 行或恢复旧行即可。

## 12. 测试

后端：

- 密码哈希/校验、会话签名/过期、CSRF 校验、登录限流。
- 运行配置合并、密钥加解密、脱敏、版本递增、worker 重建。
- 分析任务：app/url 两种目标、gate 预览、采纳/仅保存/强制/忽略。
- 维护：证据清理、版本保留、任务与审计清理。
- API 鉴权：未登录 401、错误 CSRF 403、非管理路径不可达。

前端：

- `npm run check`、`npm run build`。
- 手动走通登录、列表、详情、分析、设置、维护。

验收：

- `/management/` 登录成功，`/winapp-api` 仍正常。
- 配置 LLM 后测试连接成功；未配置时按钮禁用。
- AI 分析结果有证据引用；采纳后目录版本更新且签名通过。
- 清理操作只删除目标数据，不破坏 `current`。
- 审计记录包含操作者与时间。

## 13. 风险与取舍

- **密钥入库**：用 `CONFIG_SECRET` + SecretBox 加密；`CONFIG_SECRET` 丢失则已存密钥不可解密，需要重新填写。文档写明备份。
- **配置热加载**：worker 每轮查 version，最多延迟数秒；不追求毫秒级。
- **单实例假设**：登录限流和会话签名在单 API 实例下成立；多实例需要共享存储，v1 不支持。
- **AI 成本与不确定性**：分析是显式操作，不自动批量跑；结果必须人工确认。
- **网页提示注入**：保留 grounded 校验和隔离抓取；不执行网页指令。
- **后台暴露**：`/management/` 公网可达，靠密码 + 会话 + 限流；可选 IP 白名单。
- **SPA 路由**：FastAPI 需要回退 `index.html`，避免刷新 404。

## 14. 留给实现者的决定

- 具体组件拆分、CSS 组织、图表实现。
- 是否在 v1 增加“删除应用”和“修改密码”页面。
- 分析结果中候选官网的展示方式（列表/卡片）。
- 维护项的默认保留天数与二次确认文案。
- 是否把 `ADMIN_TOKEN` 管理接口逐步迁移到 `/management/api`（v1 保留两套）。

## 15. 验收清单

- [ ] `https://apps.mibcxb.org/management/` 可登录，未登录访问返回登录页。
- [ ] 仪表盘数字与数据库一致。
- [ ] 应用列表可搜索/筛选/分页，详情可看 release 与证据。
- [ ] 覆盖编辑有校验与审计。
- [ ] 用户提交可批准/拒绝。
- [ ] 发布可触发并显示新版本。
- [ ] AI 分析可对应用和 URL 运行，展示证据，采纳后发布。
- [ ] LLM/Search 设置可保存、脱敏、测试连接。
- [ ] 维护项可清理证据/旧版本/任务/审计，存储统计正确。
- [ ] 公开目录 `/current/index.json` 与 `/winapp-api` 不受影响。

## 16. 评审补充：关键契约

以下是对实现前必须明确的细节的裁决。CDN 信任策略已确认：默认拒绝，采纳时由管理员显式勾选加入；其余为设计决定。

### 16.1 采纳分析时的应用写入契约

对已有应用采纳：

- 不覆盖已有 `official_site`，除非管理员勾选“更新官网”。
- `download_page` 更新为分析命中的来源页。
- `official_hosts` 追加来源页的注册域；**不自动追加下载 CDN 的域**。
- `status`：有可发布直链时设为 `active`，否则 `landing`；`unresolved` 一律改为 `landing`。
- `tier` 不变；`last_run_at` 设为当前时间。
- 若该应用已有 override：
  - 只合并 `official_site` / `download_page` / `allowed_hosts` 中管理员确认的字段；
  - 保留其余 patch 和 note；
  - 审计记录 before/after。
- 下载 URL 的域不在 `official_hosts` 时：
  - 默认拒绝发布，提示“下载域不在信任列表”；
  - 管理员必须勾选“将 `<domain>` 加入 allowed_hosts”，才写入 `allowed_hosts` 并继续；
  - 该勾选写入审计。

新建应用（仅 URL 分析）：

- 新接口 `POST /management/api/apps`，字段 `key`、`display_name`、`official_site`、可选 `download_page`、`aliases`、`publisher_names`、`product_names`、`exe_names`。
- `key` 必须唯一且符合现有 slug 规则。
- `official_hosts = [registrable_domain(official_site)]`。
- `status=landing`、`tier=normal`、`next_run_at=now`。
- 写审计。

### 16.2 “强制采纳”的边界

- 只允许在 `GateOutcome.persist=True` 且 `publish=False` 时使用（典型是 G6 连续命中不足、HEAD 校验未过）。
- 不允许绕过 `persist=False`：来源/下载域不在 `official_hosts`、缺少证据引用、版本回退、版本不可比较、未 grounded 的下载 URL。
- 这些情况下 UI 禁用“强制采纳”，显示失败原因；管理员可先修正官网/信任域再重试。
- 强制采纳必须填写备注，写审计，`analysis_runs.adopted_mode="force"`。

### 16.3 分析预览的 gate 输入

- 手工分析是一次观测：`hits=1`，`previous_version` 取“最近一次已发布 release 的版本”。
- 若因此 G6 不满足，“采纳并发布”不直接可用；UI 提供“人工确认并发布”：
  - 管理员确认后，以 `hits=required_hits` 重新评估；
  - 仍要求 `persist=True`；
  - 记录 `adopted_mode="manual_verify"` 和备注，写审计。
- 默认路径尊重连续命中，人工确认是显式的、可审计的例外。

### 16.4 tier 的存储

- `tier` 直接写 `AppRow.tier`，写审计；不放进 override。
- 原因是 scheduler 直接读 `AppRow.tier`，现有 override 模型没有 `tier` 字段，放进 override 不会生效。
- `status` 仍按现有 override 的 `patch.status` 机制处理。

### 16.5 管理接口的客户端 IP

- API 继续使用 uvicorn `--proxy-headers --forwarded-allow-ips=127.0.0.1`。
- 1Panel 的 `/management/` 反代必须设置 `X-Real-IP` 和 `X-Forwarded-For`（与本设计 §11.3 一致）。
- 登录限流优先用 `request.client.host`（已由 uvicorn 从代理头解析），回退 `X-Real-IP`。
- 只按 IP 锁定，不锁定唯一管理员账号；避免攻击者用错误密码把管理员永久锁死。
- 单实例内存计数；多实例改用共享存储（v1 不支持）。

### 16.6 公开提交接口的运行时配置

- `/api/site-requests` 每次请求读取生效配置中的 `site_request_rate_limit` 和 `site_request_max_pending`。
- 读取带 5 秒进程内缓存，避免每请求查库。
- 其余运行配置只影响 worker/scheduler 的新任务。
- 这样设置页修改这两项会立即生效，符合“不必重启容器”。

### 16.7 CONFIG_SECRET 缺失或解密失败

- `CONFIG_SECRET` 缺失：`/management` 仍可登录，但密钥字段只读，设置页显示“未配置加密密钥”；保存密钥返回 400，非密钥设置仍可保存。
- 已有密文但解密失败：该字段返回 `configured=true, decryption_failed=true`，不回显明文；worker 将该字段视为未配置并记录错误，不崩溃；管理员可重新填写。
- 不因 `CONFIG_SECRET` 问题阻止 API/worker 启动，避免影响公开目录。

### 16.8 分析状态与重试

- `analysis_runs.status` 增加 `saved`。
- 语义：
  - `queued`：已创建，等待 worker；
  - `running`：本次尝试执行中；
  - `parsed`：分析成功，等待管理员处理；
  - `saved`：已写入未发布 release；
  - `adopted`：已发布（含 force / manual_verify）；
  - `rejected`：管理员忽略；
  - `failed`：任务最终失败（达到最大重试次数）。
- `fail()` 重新入队期间，状态回到 `queued`，`error` 保留最近一次错误；证据继续挂在同一 job 上。
- `adopted_mode` 记录 `publish` / `save` / `force` / `manual_verify`。
