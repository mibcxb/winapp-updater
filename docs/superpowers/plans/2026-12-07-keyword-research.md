# Keyword Research Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 客户端增加目录浏览/搜索页；静默上报搜索关键字（默认关闭）；服务端每天夜里用 AI 分析关键字并产出待审候选。

**Architecture:** 客户端只读签名目录，不实时调 AI；关键字上报走轻量公网接口。服务端新增关键字表、运行表和候选表；scheduler 每天定时入队 `keyword_research`，worker 调 LLM + Bing 产出 `pending_review` 候选；管理台新增「关键词研究」页审核。采纳复用现有 site-request/app 创建流程。

**Tech Stack:** FastAPI、SQLAlchemy 2、Alembic、Postgres 16、SvelteKit 2、Tauri 2、Rust、PyNaCl/OpenAI 兼容 LLM、Bing Search。

**Spec:** 本计划对应的对话设计（2026-12-07），已由用户确认。

## Global Constraints

- 客户端搜索页只查签名目录，不调用 AI；关键字上报由设置 `submit_search_keywords` 控制，**默认关闭**。
- 开关关闭时客户端完全不请求上报接口；开关开启时静默上报，不弹提示。
- 目录未命中时正常显示「未收录」；开关关闭时显示「去设置开启关键字上报」的入口。
- 夜间结果只进入 `pending_review`，不自动进目录；采纳走现有应用创建/刷新/发布流程。
- 上报接口不调用 AI；限长 1..100 字符、按真实客户端 IP 限流。
- 密钥只留在服务端；客户端不接触 LLM/Search 密钥。
- 未配置 LLM/Search 时夜间任务记录 `skipped`，不影响其他任务。
- 所有管理接口在 `/management/api`，使用现有 session/CSRF；审计 actor 为 `management`。
- 每个任务结束运行相关 pytest / cargo test / npm check/build。

## Review Focus

1. 开关关闭时客户端绝不上报；开启时静默上报且失败不影响搜索体验。
2. 上报接口按真实 IP 限流、按规范化关键字去重累加，且不触发 AI。
3. 夜间任务每天最多一次，预算受限，LLM/Search 未配置时安全跳过。
4. 候选只进待审；采纳后仍经过现有应用刷新/发布闸门。
5. 客户端浏览页只读目录，不因网络/API 失败阻塞本地目录浏览。

---

### Task 1: 服务端模型、迁移与运行配置

**Files:**
- Modify: `server/app/models.py`
- Create: `server/migrations/versions/20261207_0004_keyword_research.py`
- Modify: `server/app/config.py`
- Modify: `server/app/runtime_settings.py`
- Modify: `deploy/docker-compose.yml`, `deploy/.env.example`
- Test: `server/tests/test_migrations.py`, `server/tests/test_runtime_settings.py`

**Interfaces:**
- `KeywordSearchRow` (`keyword_searches`): `id` int PK, `keyword` String(200), `normalized` String(200) unique index, `count` int default 1, `first_seen_at`, `last_seen_at`, `last_analyzed_at` nullable.
- `KeywordResearchRunRow` (`keyword_research_runs`): `id` int PK, `run_date` String(10) unique, `status` String(20), `stats` JSON, `error` Text nullable, `created_at`, `finished_at` nullable.
- `KeywordResearchRow` (`keyword_research`): `id` int PK, `run_id` FK, `keyword` String(200), `normalized` String(200), `decision` String(20), `reason` Text, `queries` JSON, `candidates` JSON, `status` String(20) default `pending_review`, `note` Text, `created_at`, `updated_at`.
- Runtime fields: `keyword_research_enabled` bool=True, `keyword_research_hour` int=3 (0..23), `keyword_research_max_keywords` int=50 (1..200), `keyword_research_queries_per_keyword` int=2 (1..5), `keyword_research_cooldown_days` int=30 (1..365), `keyword_retention_days` int=180 (1..3650), `keyword_report_rate_limit` int=20 (1..1000), `keyword_report_daily_limit` int=100 (0..10000). `0` daily limit disables reporting server-side.
- Env defaults mirror fields; compose api/worker env add them (scheduler reads runtime settings).
- `TZ: Asia/Shanghai` on api/worker/scheduler so “夜里” is CST.

- [ ] Step 1: 写迁移/设置测试（表存在、downgrade、范围校验；客户端上报开关默认 false，服务端夜间任务默认 true）。
- [ ] Step 2: 运行确认失败。
- [ ] Step 3: 实现模型、迁移、配置字段、`EDITABLE_FIELDS`/校验、compose/env/TZ。
- [ ] Step 4: 运行 `pytest tests/test_migrations.py tests/test_runtime_settings.py -q`。
- [ ] Step 5: 提交 `feat(keyword): add keyword research tables and settings`。

### Task 2: 公网关键字上报接口

**Files:**
- Create: `server/app/keyword_report.py`
- Modify: `server/app/api.py`
- Test: `server/tests/test_keyword_report.py`

**Interfaces:**
- `normalize_keyword(value: str) -> str`: trim, lower, collapse whitespace, max 200.
- `class KeywordReportLimiter`: `__init__(max_per_hour=20, max_per_day=100)`, `allow(ip: str) -> bool`, `record(ip: str) -> None` (or combined `check_and_record`).
- `record_keyword(session, query: str) -> KeywordSearchRow`: normalize, upsert by normalized (`count += 1`, `last_seen_at=now`), commit.
- `POST /api/search-keywords` body `{query: str}`: session dependency from `build_router`; validate 1..100 chars after trim; real client IP from `X-Real-IP`/`X-Forwarded-For` first, fallback `request.client.host`; if server daily limit 0 → 503; rate limit → 429; return `{"ok": true}`. No AI call.
- Use `load_effective_settings(session, env)` for limits (5s cache via `RuntimeSettingsCache`).

- [ ] Step 1: 写测试：空/超长 400；首次创建；重复规范化累加 count；限流 429；daily=0 503；不调用 LLM/Search（断言无网络）。
- [ ] Step 2: 运行失败。
- [ ] Step 3: 实现 limiter、upsert、路由；在 `build_router` 挂载。
- [ ] Step 4: 运行 `pytest tests/test_keyword_report.py tests/test_api.py -q`。
- [ ] Step 5: 提交 `feat(keyword): record client search keywords`。

### Task 3: 夜间关键字研究任务与调度

**Files:**
- Create: `server/app/keyword_research.py`
- Modify: `server/app/pipeline.py` (`handle_job` 支持 `keyword_research`)
- Modify: `server/app/scheduler.py`
- Modify: `server/app/worker.py`（`Deps` 已有 search/llm；无需新依赖）
- Test: `server/tests/test_keyword_research.py`, `server/tests/test_scheduler.py`（或现有 scheduler 测试）

**Interfaces:**
- `run_keyword_research(session, deps: Deps) -> None`:
  - 取本地日期 `date.today().isoformat()`；若 `KeywordResearchRunRow` 当天已存在则返回。
  - 创建 run（`status="running"`）；若无 `deps.search`/`deps.llm` 或 `llm` 未配置，置 `skipped`/error 并返回。
  - 选 `KeywordSearchRow`：`last_analyzed_at is null or < now - cooldown`，按 count desc/last_seen desc，limit max_keywords。
  - LLM #1：输入关键字列表，输出 `{items:[{keyword, normalized, should_search: bool, reason, queries: [str]}]}`；校验/截断 queries 到 `queries_per_keyword`。
  - 对每个 `should_search`：对每个 query 调 `deps.search.search(query, limit=5)`；去重 hits；LLM #2 输入 keyword + hits（title/url/snippet），输出 `{software_exists: bool, candidates:[{name, official_site, download_page, confidence, reason}]}`。
  - 校验候选 URL：必须是 hits 中出现过的 https URL；否则丢弃。写入 `KeywordResearchRow`，`decision="search"`/`no_match"`，`status="pending_review"`。
  - 更新每个关键字的 `last_analyzed_at`；run 置 `completed`，stats。
- `schedule_keyword_research(session, now: datetime | None = None) -> int | None`:
  - `now` 为本地时间；若 `enabled` 且 `now.hour >= hour` 且当天无 run，`enqueue(session, "keyword_research", "__keyword_research__")`；返回 job id 或 None。
- Scheduler main 每轮 `load_effective_settings(session, settings)` 并调用 `schedule_keyword_research`；仍保留 `schedule_due`/`expire_stale`。
- `handle_job` 增加 `elif job.type == "keyword_research": run_keyword_research(session, deps)`。

- [ ] Step 1: 写测试：无 LLM 时 run skipped；有 fake LLM/search 时产出 pending_review 候选；URL 不在 hits 时丢弃；同一天不重复创建 run；scheduler 在 hour 前不入队、hour 后入队、当天已有 run 不入队。
- [ ] Step 2: 运行失败。
- [ ] Step 3: 实现任务、调度、pipeline 接入。
- [ ] Step 4: 运行 `pytest tests/test_keyword_research.py tests/test_scheduler_pipeline.py -q`。
- [ ] Step 5: 提交 `feat(keyword): nightly keyword research job`。

### Task 4: 管理端关键词研究 API 与页面

**Files:**
- Modify: `server/app/management/router.py`（或新增 `server/app/management/keyword_research.py` 服务）
- Create: `management/src/routes/keyword-research/+page.svelte`
- Modify: `management/src/routes/+layout.svelte`（导航）
- Test: `server/tests/test_management_keyword_research.py`

**Interfaces:**
- `GET /management/api/keyword-research?status=pending_review&limit=100` → `{items: [...]}`。
- `GET /management/api/keyword-research/{id}` → 详情（keyword、decision、reason、queries、candidates、status、note、created_at）。
- `POST /management/api/keyword-research/{id}/approve` body `{candidate_index: int, note: str}`:
  - 校验 status=`pending_review`、candidate index、candidate `official_site` https。
  - 创建 `SiteRequestRow(id=secrets.token_hex(16), display_name=candidate.name or keyword, url=official_site, status="parsed", submitter_hash="keyword-research", result={source_url: official_site, download_url: candidate.download_page, confidence, evidence_quote: reason})`。
  - 调用 `approve_request(session, request_id, note, actor="management")` 创建 app 并入队 refresh；research.status=`approved`；audit。
- `POST /management/api/keyword-research/{id}/reject` body `{note}`；status=`rejected`；audit。
- UI：列表待审、候选详情、采纳/忽略；导航新增「关键词研究」。

- [ ] Step 1: 写 API 测试：列表/详情/采纳创建 app 并入队/拒绝/非 pending 409/CSRF。
- [ ] Step 2: 运行失败。
- [ ] Step 3: 实现 API + 页面 + 导航。
- [ ] Step 4: 运行 `pytest tests/test_management_keyword_research.py -q`；`cd management; npm run check; npm run build`。
- [ ] Step 5: 提交 `feat(keyword): add management review for keyword research`。

### Task 5: 客户端设置与 Tauri 命令

**Files:**
- Modify: `client/src-tauri/src/state.rs`
- Modify: `client/src/lib/types.ts`
- Modify: `client/src-tauri/src/commands.rs`
- Modify: `client/src-tauri/src/lib.rs`
- Test: `client/src-tauri/tests/state_test.rs`（或现有）

**Interfaces:**
- `Settings` 新增 `#[serde(default)] pub submit_search_keywords: bool`，默认 `false`；TS `submit_search_keywords: boolean`。
- `#[tauri::command] pub async fn load_catalog(state) -> Result<Vec<CatalogEntry>, AppError>`：用 `settings.catalog_url`、`cache_dir`、`keyring`、`proxy_url`；优先 `load_cached`，缺失/过期（24h）时 `fetch_catalog`；缓存到 `state.catalog`；返回 entries。无需本地扫描。
- `#[tauri::command] pub async fn record_search_keyword(state, query: String) -> Result<(), AppError>`：若 `!settings.submit_search_keywords` 或 `api_url` 空，直接 Ok；否则 POST `{base}/api/search-keywords` `{query}`，20s 超时、走代理；非 2xx 返回 `E_KEYWORD_REPORT`（前端静默忽略）。
- 注册两个命令到 `lib.rs`。
- 设置页新增开关「提交搜索关键字（帮助收录新应用）」默认关闭，说明“关闭时不会上报”。

- [ ] Step 1: 写 Rust 测试：旧 settings JSON 无字段时默认 false；新字段 roundtrip。
- [ ] Step 2: 运行失败。
- [ ] Step 3: 实现字段/命令/注册/设置 UI。
- [ ] Step 4: `cd client/src-tauri; cargo fmt; cargo clippy; cargo test`；`cd client; npm run check; npm run build`。
- [ ] Step 5: 提交 `feat(client): add keyword reporting setting and catalog loader`。

### Task 6: 客户端浏览/搜索页

**Files:**
- Modify: `client/src/routes/+page.svelte`
- Maybe create `client/src/lib/components/`（不大则单页实现）
- Test: frontend `npm run check/build`；Rust tests unaffected

**Interfaces:**
- `View = "main" | "browse" | "settings" | "about"`；header 新增「浏览」按钮。
- `browse` 状态：`catalogEntries: CatalogEntry[]`、`browseQuery: string`、`browseLoading/error`、`browseSearched: boolean`。
- 进入 browse 时 `invoke("load_catalog")`；本地过滤 `display_name`/`key`/`aliases`/`join match_info`（publisher/product/exe）。
- 搜索提交时：若 `settings.submit_search_keywords`，静默 `invoke("record_search_keyword", { query })`，忽略错误。
- 无结果：显示「未收录」；若开关关闭，显示「去设置开启关键字上报，帮助收录新应用」按钮 → `view="settings"`。
- 结果列表：display_name、latest.version、status、official_site/download_page（`open_url`），不显示 AI。
- 不阻塞本地浏览：目录加载失败显示错误，但保留已有条目/空状态。

- [ ] Step 1: 实现 browse 视图和导航。
- [ ] Step 2: `cd client; npm run check; npm run build`。
- [ ] Step 3: 手工 dev 验证：目录列表、命中搜索、未命中提示、开关关闭不上报、开启后静默。
- [ ] Step 4: 提交 `feat(client): add catalog browse and search page`。

### Task 7: 文档、测试与部署

**Files:**
- Modify: `docs/运维手册.md`, `docs/发布手册.md`
- Test: full backend/frontend suites

**Content:**
- 关键字上报开关默认关闭、管理台开启；夜间任务时间/预算/保留期；待审流程；LLM/Search 前置条件。
- 部署：迁移 `20261204_0003 → 20261207_0004`；重建 server + client；设置 LLM/Search；手动触发/等待夜间任务；管理台审核。
- 验证：客户端搜索目录、未收录提示、开关关闭不上报、开启后 `keyword_searches` 增加、管理台待审出现、采纳后 app 入队。

- [ ] Step 1: 更新文档。
- [ ] Step 2: 运行 `pytest -q`、`ruff check app tests`、客户端 `cargo test/clippy/fmt`、`npm run check/build`。
- [ ] Step 3: 提交 `docs: document keyword research operations`。
