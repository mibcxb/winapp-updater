# Management Console Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有 FastAPI 服务端内嵌一个 SvelteKit 管理台，提供收录查看、AI 官网分析、运行参数、维护和审计能力。

**Architecture:** 管理台 SPA 由 API 容器在 `/management` 提供，管理接口在 `/management/api`，使用独立管理员密码和 HttpOnly 会话；运行参数存入 `runtime_settings` 并加密，worker 热加载；AI 分析复用现有抓取/LLM 流程，结果先预览再采纳。公开目录和 `/api` 保持不变。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2、Alembic、Postgres 16、PyNaCl、SvelteKit 2 + Svelte 5 + adapter-static、Docker Compose、1Panel OpenResty。

**Spec:** `docs/superpowers/specs/2026-12-04-management-console-design.md`

## Global Constraints

- 所有管理接口只在 `/management/api` 下；`/api` 与 `/winapp-api` 的现有行为不变。
- 管理台公开地址为 `https://apps.mibcxb.org/management/`，不叫 admin。
- 管理员密码哈希用 `hashlib.scrypt`；会话用 HMAC-SHA256；密钥加密用 PyNaCl `SecretBox`，不新增重型依赖。
- `MANAGEMENT_UI_PASSWORD_HASH`、`SESSION_SECRET` 缺失时管理台返回 503；`CONFIG_SECRET` 缺失时密钥字段只读。
- 任何响应、日志、审计不得出现明文密钥；`GET /settings` 只返回掩码或 `configured` 标记。
- 采纳分析时，下载域不在 `official_hosts` 默认拒绝；必须显式 `allow_host` 才写入并审计。
- 强制采纳只允许 `persist=True` 且 `publish=False`；不得绕过 `persist=False`。
- 每个任务结束运行相关 pytest；涉及前端时运行 `npm run check` 和 `npm run build`。
- 每个任务独立提交，提交信息用 `feat(management): ...` / `test(management): ...`。

## Review Focus

1. 未登录或 CSRF 不匹配时，`/management/api` 的任何变更必须返回 401/403，不能被静态 SPA 回退吞掉。
2. `GET /settings`、审计和错误日志绝不能泄露 `llm_api_key` / `search_api_key`；`CONFIG_SECRET` 缺失或解密失败不能导致 API/worker 崩溃。
3. 采纳分析的信任边界：跨域下载必须被拒绝，除非显式 `allow_host`；`force` 不能绕过 `persist=False`。
4. 运行配置热加载：worker 必须在下一次循环使用新 LLM/Search 配置；公开提交接口的限制必须不重启即可生效。
5. SPA 深链接刷新必须返回 `index.html`，但 `/management/api/*` 必须仍由 API 路由处理。

---

### Task 1: 管理台认证原语

**Files:**
- Create: `server/app/management/__init__.py`
- Create: `server/app/management/auth.py`
- Test: `server/tests/test_management_auth.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `hash_password(password: str, *, n: int = 2**14, r: int = 8, p: int = 1, salt: bytes | None = None) -> str`
  - `verify_password(password: str, encoded: str) -> bool`
  - `sign_session(claims: dict, secret: str) -> str`
  - `verify_session(token: str, secret: str, *, now: datetime | None = None) -> dict | None`
  - `new_csrf() -> str`
  - `class LoginLimiter` with `__init__(max_failures: int = 5, window_s: float = 300, lock_s: float = 300)`, `allow(ip: str, now: float | None = None) -> bool`, `record_failure(ip: str, now: float | None = None) -> None`, `record_success(ip: str) -> None`
  - `client_ip(request: Request) -> str`

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_management_auth.py`:

```python
from datetime import UTC, datetime, timedelta

from starlette.requests import Request

from app.management.auth import (
    LoginLimiter,
    client_ip,
    hash_password,
    new_csrf,
    sign_session,
    verify_password,
    verify_session,
)


def test_password_roundtrip_and_reject():
    encoded = hash_password("correct horse", salt=b"0123456789abcdef")
    assert verify_password("correct horse", encoded)
    assert not verify_password("wrong", encoded)


def test_session_tamper_and_expiry():
    token = sign_session({"sub": "management", "csrf": "abc"}, "s" * 32)
    assert verify_session(token, "s" * 32)["csrf"] == "abc"
    assert verify_session(token + "x", "s" * 32) is None
    expired = sign_session(
        {"sub": "management", "csrf": "abc", "exp": int((datetime.now(UTC) - timedelta(seconds=1)).timestamp())},
        "s" * 32,
    )
    assert verify_session(expired, "s" * 32) is None


def test_login_limiter_locks_by_ip_only():
    limiter = LoginLimiter(max_failures=2, window_s=300, lock_s=300)
    limiter.record_failure("1.1.1.1", now=0)
    limiter.record_failure("1.1.1.1", now=1)
    assert not limiter.allow("1.1.1.1", now=2)
    assert limiter.allow("2.2.2.2", now=2)
    limiter.record_success("1.1.1.1")
    assert limiter.allow("1.1.1.1", now=3)


def test_client_ip_prefers_forwarded_header():
    scope = {"type": "http", "headers": [(b"x-real-ip", b"3.3.3.3")], "client": ("10.0.0.1", 1)}
    assert client_ip(Request(scope)) == "3.3.3.3"
```

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_auth.py -q` (workdir `server`)
Expected: FAIL with `ModuleNotFoundError` / missing names.

- [ ] **Step 3: 实现**

`auth.py` 要点：
- scrypt 编码格式 `scrypt$<n>$<r>$<p>$<salt_b64>$<hash_b64>`；`verify_password` 解析并 `hmac.compare_digest`。
- 会话载荷 base64url(JSON) + `.` + base64url(HMAC-SHA256(payload, secret))；`sign_session` 若 claims 无 `iat`/`exp` 则补 `iat=now`、`exp=now+12h`。
- `verify_session` 校验签名、`exp > now`，返回 claims 或 `None`。
- `LoginLimiter` 用 `dict[str, deque[float]]` 记录失败时间，窗口内失败数达到 `max_failures` 后锁定 `lock_s` 秒；只按 IP，不按账号。
- `client_ip` 先读 `X-Real-IP`，再读 `X-Forwarded-For` 第一段，回退 `request.client.host`。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_auth.py -q`
Expected: PASS.

- [ ] **Step 5: Ruff 与提交**

Run: `server\.venv\Scripts\python -m ruff check app tests`
Expected: `All checks passed!`

```bash
git add server/app/management/__init__.py server/app/management/auth.py server/tests/test_management_auth.py
git commit -m "feat(management): add auth primitives"
```

---

### Task 2: 运行配置模型、加密与合并

**Files:**
- Modify: `server/app/config.py`
- Modify: `server/app/models.py`
- Create: `server/app/runtime_settings.py`
- Test: `server/tests/test_runtime_settings.py`

**Interfaces:**
- Consumes: `Settings`, `Base`.
- Produces:
  - Models `RuntimeSettingsRow`（`id`、`data`、`version`、`updated_at`、`updated_by`）与 `AnalysisRow`（见 Spec §7.1）。
  - `SECRET_FIELDS: frozenset[str] = frozenset({"llm_api_key", "search_api_key"})`
  - `EDITABLE_FIELDS: dict[str, type]`
  - `class RuntimeSettingsError(Exception)`
  - `ensure_runtime_settings(session: Session, env: Settings) -> RuntimeSettingsRow`
  - `load_effective_settings(session: Session, env: Settings | None = None) -> Settings`
  - `get_runtime_version(session: Session) -> int`
  - `save_runtime_settings(session: Session, patch: dict, *, updated_by: str, env: Settings) -> RuntimeSettingsRow`
  - `masked_settings(session: Session, env: Settings) -> dict`
  - `encrypt_secret(value: str, config_secret: str) -> str`
  - `decrypt_secret(value: str, config_secret: str) -> str`
  - `class RuntimeSettingsCache` with `get(session: Session, env: Settings) -> Settings`（5 秒缓存）。

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_runtime_settings.py`，覆盖：
- 空库时 `ensure_runtime_settings` 用 env 建行，`version=0`。
- `save_runtime_settings({"llm_model": "deepseek-chat"}, ...)` 后 `load_effective_settings` 返回新模型，`version` 递增。
- `llm_api_key` 入库为密文（不等于明文），`masked_settings` 只返回 `configured=True` 和末 4 位。
- 非法字段 `{"database_url": "..."}` 抛 `RuntimeSettingsError`。
- `CONFIG_SECRET=""` 时保存密钥抛 `RuntimeSettingsError`，非密钥字段仍可保存。
- 密文被篡改时 `load_effective_settings` 返回空密钥且不抛异常。

测试使用 `sqlite+pysqlite:///:memory:` + `StaticPool`，并 `init_db(engine)`。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_runtime_settings.py -q`
Expected: FAIL with missing module/classes.

- [ ] **Step 3: 实现**

`config.py` 增加三个字段并从 env 读取：
`management_ui_password_hash`、`session_secret`、`config_secret`。

`models.py` 增加两个模型：
- `RuntimeSettingsRow`：`__tablename__="runtime_settings"`，`id` 主键默认 1，`data` JSON，`version` Integer 默认 0，`updated_at`，`updated_by`。
- `AnalysisRow`：按 Spec §7.1 的字段；`target_type`、`status` 索引，`app_key` 索引。

`runtime_settings.py`：
- `EDITABLE_FIELDS` 覆盖 Spec §6.1 的全部可配置字段，值为 `int`/`float`/`bool`/`str`。
- `ensure_runtime_settings` 幂等；`load_effective_settings` 用 `dataclasses.replace` 合并。
- `save_runtime_settings` 校验 key 在 `EDITABLE_FIELDS`，密钥字段用 `encrypt_secret` 加密；`version += 1`；写审计由调用方负责。
- `masked_settings` 对 `SECRET_FIELDS` 返回 `{"configured": bool, "last4": "..."}`，其余返回值。
- `encrypt_secret`/`decrypt_secret` 用 `SecretBox(hashlib.sha256(config_secret.encode()).digest())`，密文前缀 `enc:`。
- `RuntimeSettingsCache` 以 `(id(session.bind), version)` 为键缓存 5 秒。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_runtime_settings.py -q`
Expected: PASS.

- [ ] **Step 5: Ruff 与提交**

Run: `server\.venv\Scripts\python -m ruff check app tests`
Expected: `All checks passed!`

```bash
git add server/app/config.py server/app/models.py server/app/runtime_settings.py server/tests/test_runtime_settings.py
git commit -m "feat(management): add runtime settings with encrypted secrets"
```

---

### Task 3: 管理台数据库迁移

**Files:**
- Create: `server/migrations/versions/20261204_0003_management_console.py`
- Modify: `server/tests/test_migrations.py`

**Interfaces:**
- Consumes: revision `20261120_0002`.
- Produces: tables `runtime_settings`、`analysis_runs`，可 `upgrade head` / `downgrade 20261120_0002`。

- [ ] **Step 1: 写失败测试**

在 `server/tests/test_migrations.py` 增加：

```python
def test_management_console_migration_creates_tables(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'management.db'}"
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)

    command.upgrade(config, "20261120_0002")
    assert not {"runtime_settings", "analysis_runs"} & set(inspect(engine).get_table_names())

    command.upgrade(config, "head")
    tables = set(inspect(engine).get_table_names())
    assert {"runtime_settings", "analysis_runs"} <= tables

    command.downgrade(config, "20261120_0002")
    assert not {"runtime_settings", "analysis_runs"} & set(inspect(engine).get_table_names())
```

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_migrations.py::test_management_console_migration_creates_tables -q`
Expected: FAIL because tables missing.

- [ ] **Step 3: 实现迁移**

`20261204_0003_management_console.py`：
- `revision = "20261204_0003"`，`down_revision = "20261120_0002"`。
- `upgrade()` 建 `runtime_settings`（`id` PK、`data` JSON、`version` int、`updated_at`、`updated_by`）和 `analysis_runs`（Spec §7.1 字段 + 索引）。
- `downgrade()` 按依赖顺序删表。
- 使用 `sa.JSON()`，兼容 SQLite 与 Postgres。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_migrations.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/migrations/versions/20261204_0003_management_console.py server/tests/test_migrations.py
git commit -m "feat(management): add runtime settings and analysis tables"
```

---

### Task 4: 管理台路由骨架与登录

**Files:**
- Create: `server/app/management/router.py`
- Modify: `server/app/main.py`
- Test: `server/tests/test_management_login.py`

**Interfaces:**
- Consumes: Task 1 auth primitives, Task 2 settings.
- Produces:
  - `build_management_router(get_session, get_settings) -> APIRouter`，prefix `/management/api`。
  - `POST /management/api/login`、`POST /logout`、`GET /session`。
  - 依赖 `require_session(request: Request) -> dict`、`require_csrf(request: Request, claims=Depends(require_session)) -> None`，供后续任务复用。
  - `create_app` 包含该 router。

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_management_login.py`，fixture 设置：
`MANAGEMENT_UI_PASSWORD_HASH=hash_password("pw")`、`SESSION_SECRET="s"*32`、`CONFIG_SECRET="c"*32`、`SIGNING_KEY_B64`。

测试：
- `POST /management/api/login {"password":"pw"}` → 200，响应 Set-Cookie 含 `winapp_management` 且 `HttpOnly`。
- 错误密码 → 401。
- 未带 Cookie `GET /management/api/session` → 401。
- 登录后 `GET /session` → 200，返回 `csrf_token` 非空。
- `POST /logout` 带 Cookie 和 `X-CSRF-Token` → 200，随后 `/session` → 401。
- `SESSION_SECRET` 为空时登录 → 503。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_login.py -q`
Expected: FAIL with 404 / missing router.

- [ ] **Step 3: 实现**

`router.py`：
- 闭包内 `limiter = LoginLimiter(...)`。
- `login`：校验配置存在，`verify_password`，失败 `limiter.record_failure(client_ip(request))` 并 401；成功 `record_success`，`sign_session({"sub":"management","csrf":new_csrf()}, session_secret)`，`response.set_cookie("winapp_management", token, httponly=True, secure=request.url.scheme == "https", samesite="lax", path="/management", max_age=43200)`。生产由 1Panel 设置 `X-Forwarded-Proto: https`，uvicorn 解析后 `request.url.scheme` 为 `https`；本地 `npm run dev` 为 http，不加 Secure 以便登录。
- `session`：`require_session` 后返回 `{"authenticated": True, "csrf_token": claims["csrf"], "expires_at": claims["exp"]}`。
- `logout`：`require_csrf` 后 `delete_cookie`。
- `require_session`：读 Cookie，`verify_session`，失败 401；返回 claims。
- `require_csrf`：比较 `X-CSRF-Token` 与 claims["csrf"]，失败 403。

`main.py`：`app.include_router(build_management_router(get_session, lambda: settings))`。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_login.py tests\test_management_auth.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/management/router.py server/app/main.py server/tests/test_management_login.py
git commit -m "feat(management): add login session and CSRF"
```

---

### Task 5: 设置页 API 与连接测试

**Files:**
- Modify: `server/app/management/router.py`
- Test: `server/tests/test_management_settings.py`

**Interfaces:**
- Consumes: Task 2 runtime settings, Task 4 `require_session`/`require_csrf`.
- Produces:
  - `GET /management/api/settings` → `{"settings": {...masked...}, "version": int}`
  - `PUT /management/api/settings` → `{"version": int}`
  - `POST /management/api/settings/test-llm` → `{"ok": bool, "latency_ms": int, "error": str | None}`
  - `POST /management/api/settings/test-search` → `{"ok": bool, "count": int, "error": str | None}`
  - Pydantic `RuntimeSettingsUpdate`，只允许 `EDITABLE_FIELDS`。
  - Pydantic `LlmTestRequest`（可选 `base_url`、`api_key`、`model`、`timeout_s`）与 `SearchTestRequest`（可选 `provider`、`api_key`）。

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_management_settings.py`，复用登录 helper。测试：
- 未登录 GET → 401。
- 登录后 GET：`llm_api_key` 不出现明文，含 `configured`。
- PUT 合法字段 → 200，GET 反映新值，`version` 增加。
- PUT `{"database_url": "x"}` → 400。
- PUT 不带 `X-CSRF-Token` → 403。
- test-llm：monkeypatch `app.management.router.OpenAiCompatibleClient` 返回假客户端，断言 `ok=True`；抛异常时 `ok=False`。
- test-search：monkeypatch `BingSearch.search` 返回 2 条，断言 `count=2`。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_settings.py -q`
Expected: FAIL with 404.

- [ ] **Step 3: 实现**

在 `router.py` 增加：
- `settings_get`、`settings_put`（写 `AuditRow(actor="management", action="settings.update", detail={"keys": sorted(patch)})`）。
- `test_llm`：用请求体覆盖已保存值，构造 `OpenAiCompatibleClient(base_url, api_key, model, timeout_s)`，调用 `complete_json("只输出 JSON", "ping", {})`，计时并捕获 `Exception`。
- `test_search`：`BingSearch(api_key).search("winapp-updater", 3)`；`provider=="fake"` 时用 `FakeSearch`。
- 所有 PUT/测试接口要求 `require_csrf`。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_settings.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/management/router.py server/tests/test_management_settings.py
git commit -m "feat(management): add settings API and connection tests"
```

---

### Task 6: 仪表盘与应用管理 API

**Files:**
- Create: `server/app/management/apps.py`
- Create: `server/app/management/storage.py`
- Modify: `server/app/management/router.py`
- Test: `server/tests/test_management_apps.py`

**Interfaces:**
- Consumes: models, jobs, publish.
- Produces:
  - `storage_stats(settings: Settings) -> dict`，返回 `{"releases": {"bytes": int, "files": int}, "current": {...}, "evidence": {...}}`。
  - `GET /management/api/dashboard`
  - `GET /management/api/apps?q=&status=&page=&size=`
  - `GET /management/api/apps/{key}`
  - `POST /management/api/apps`（创建）
  - `PATCH /management/api/apps/{key}`（status/tier）
  - `POST /management/api/apps/{key}/refresh`
  - `POST /management/api/apps/{key}/hash`
  - `PUT/DELETE /management/api/apps/{key}/override`
  - `POST /management/api/apps/batch`
  - `create_app_row(session, *, key, display_name, official_site, download_page=None, aliases=None, publisher_names=None, product_names=None, exe_names=None, actor="management") -> AppRow`
  - `update_app_fields(session, key, *, status=None, tier=None, actor="management") -> AppRow`

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_management_apps.py`，测试：
- dashboard 返回 `apps_total`、`by_status`、`jobs`、`last_publish`、`storage` 键。
- apps 列表按 `q` 和 `status` 过滤、分页。
- 详情含 `history`、`override`。
- 创建应用：重复 key 409；`official_hosts` 为注册域；`status=landing`。
- PATCH tier 直接改 `AppRow.tier`；PATCH status 写入 override。
- override PUT 缺 note 400；DELETE 后 override 为空。
- refresh/hash 入队；重复入队 409。
- batch 刷新返回入队数量。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_apps.py -q`
Expected: FAIL with 404.

- [ ] **Step 3: 实现**

`apps.py`：
- `create_app_row`：校验 key 唯一、`official_site` 合法，`official_hosts=[registrable_domain(host)]`，写审计。
- `update_app_fields`：`tier` 直接改 `AppRow.tier`；`status` 合并进 `OverrideRow.patch`（保留已有字段），写审计。
- `batch_refresh`：逐个 `enqueue(session, "refresh_app", key)`，返回成功数。

`router.py`：
- dashboard 用 `func.count` 分组；`last_publish` 取 `PublishRunRow` 最新；`storage` 调用 `storage_stats(settings)`；Task 8 的 `/maintenance/storage` 复用同一函数。
- apps 端点复用现有 `api.py` 的查询逻辑，但走 session 鉴权。
- override PUT 直接 `from app.api import _validate_override_patch` 复用现有校验，不复制校验逻辑。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_apps.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/management/apps.py server/app/management/router.py server/tests/test_management_apps.py
git commit -m "feat(management): add dashboard and app management"
```

---

### Task 7: 任务、证据与用户提交 API

**Files:**
- Create: `server/app/site_requests.py`
- Modify: `server/app/management/router.py`
- Test: `server/tests/test_management_jobs.py`

**Interfaces:**
- Consumes: `JobRow`、`EvidenceRow`、`SiteRequestRow`。
- Produces:
  - `GET /management/api/jobs?status=&type=&key=`
  - `GET /management/api/jobs/{id}`
  - `GET /management/api/jobs/{id}/evidence`
  - `GET /management/api/evidence/{id}`（鉴权后返回文件）
  - `GET /management/api/site-requests?status=`
  - `POST /management/api/site-requests/{id}/approve`
  - `POST /management/api/site-requests/{id}/reject`

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_management_jobs.py`，测试：
- jobs 按 status/type/key 过滤，最多 200 条。
- evidence 列表返回 kind/url/sha256，不返回绝对路径。
- `GET /evidence/{id}` 返回文件内容；路径在 `EVIDENCE_DIR` 外时 403/404（防目录穿越）。
- site-requests 列表、approve（仅 parsed）、reject（已 finalized 409）。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_jobs.py -q`
Expected: FAIL with 404.

- [ ] **Step 3: 实现**

- 证据读取：`base = Path(settings.evidence_dir).resolve()`；`path = Path(row.path).resolve()`；`path.is_relative_to(base)` 不满足则 404；`FileResponse(path, media_type=...)`。
- approve/reject 复用 `api.py` 的逻辑；如果提取公共函数成本高，调用 `build_router` 内的实现不可行，计划要求把 `_approve_site_request` / `_reject_site_request` 提取到 `server/app/site_requests.py`，两边共用。测试至少覆盖 approve 只在 `parsed` 状态可用。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_jobs.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/site_requests.py server/app/management/router.py server/tests/test_management_jobs.py
git commit -m "feat(management): add jobs evidence and site request APIs"
```

---

### Task 8: 发布、维护与审计 API

**Files:**
- Modify: `server/app/publish.py`
- Modify: `server/app/management/router.py`
- Test: `server/tests/test_management_maintenance.py`

**Interfaces:**
- Consumes: `LocalStorage`、`purge_evidence`、`PublishRunRow`、`AuditRow`。
- Produces:
  - `POST /management/api/publish`（`force`、`note`）
  - `GET /management/api/publish/runs`
  - `POST /management/api/maintenance/purge-evidence`（`older_than_days` 或 `all`）
  - `POST /management/api/maintenance/prune-releases`（`keep`）
  - `POST /management/api/maintenance/purge-jobs`（`older_than_days`、`statuses`）
  - `POST /management/api/maintenance/purge-audit`（`older_than_days`）
  - `GET /management/api/maintenance/storage`
  - `GET /management/api/audit`
  - `LocalStorage.prune(keep: int | None = None) -> int`

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_management_maintenance.py`，测试：
- `LocalStorage.prune(keep=2)` 只保留最新 2 个 `releases/*`，不删除 `current`。
- purge-evidence `all=True` 删除证据行与文件；`older_than_days` 只删过期。
- purge-jobs 删除 done/failed 旧任务及其证据，不删 queued/running。
- purge-audit 按时间删除。
- storage 返回 `releases`、`current`、`evidence` 的 `bytes` 与 `files`。
- publish 返回 `catalog_version`；无变化时返回上次版本。
- 审计列表按时间倒序。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_maintenance.py -q`
Expected: FAIL.

- [ ] **Step 3: 实现**

- `LocalStorage.prune`：复用 `_prune` 的保留逻辑，但允许传入 `keep`；跳过 `current`。
- `purge_jobs`：先查旧 job id，删除对应 `EvidenceRow` 和文件，再删 `JobRow`；`statuses` 只允许 `done`/`failed`。
- `storage`：`sum(p.stat().st_size for p in root.rglob("*") if p.is_file())`，捕获 `OSError`。
- 所有变更写 `AuditRow(actor="management", action=...)`；审计 detail 不含密钥。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_maintenance.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/publish.py server/app/management/router.py server/tests/test_management_maintenance.py
git commit -m "feat(management): add publish maintenance and audit APIs"
```

---

### Task 9: AI 分析服务与采纳契约

**Files:**
- Modify: `server/app/models.py`（若 Task 2 未加 `AnalysisRow`）
- Create: `server/app/management/analysis.py`
- Test: `server/tests/test_analysis_service.py`

**Interfaces:**
- Consumes: `AnalysisRow`、`AppRow`、`ReleaseRow`、`evaluate`、`upsert_release`、`publish_catalog`、`LocalStorage`。
- Produces:
  - `create_analysis(session, *, target_type: str, app_key: str | None, url: str | None, created_by: str) -> AnalysisRow`
  - `get_analysis(session, analysis_id: str) -> AnalysisRow | None`
  - `list_analyses(session, status: str | None = None, limit: int = 100) -> list[AnalysisRow]`
  - `adopt_analysis(session, analysis_id: str, *, mode: str, note: str, allow_host: bool, settings: Settings, app_key: str | None = None) -> dict`
  - `reject_analysis(session, analysis_id: str, note: str) -> None`
  - `class AnalysisConflict(Exception)`

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_analysis_service.py`，构造一个 `AnalysisRow(status="parsed", result={...candidate...})` 和 `AppRow`。测试：
- `create_analysis(target_type="app", app_key=...)` 从 `official_site` 取 URL；没有则抛 `AnalysisConflict`。
- `create_analysis(target_type="url")` 校验 URL；非法 URL 抛 `AnalysisConflict`。
- `adopt_analysis(mode="publish")`：gate 通过时写 release、`published=True`、`adopted`、返回 `catalog_version`。
- 下载域不在 `official_hosts` 且 `allow_host=False`：抛 `AnalysisConflict`，不写 release。
- `allow_host=True`：把域加入 `official_hosts` 并写审计。
- `mode="force"` 且 `persist=False`：抛 `AnalysisConflict`。
- `mode="force"` 且 `persist=True, publish=False`：写 release 并 `adopted_mode="force"`。
- `mode="manual_verify"`：以 `hits=required_hits` 重新评估，需 note。
- `mode="save"`：写未发布 release，`status="saved"`。
- `reject_analysis` 设置 `rejected`。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_analysis_service.py -q`
Expected: FAIL.

- [ ] **Step 3: 实现**

- `create_analysis`：`target_type` 只能是 `app`/`url`；`app` 必须有 `official_site` 或 `download_page`；`url` 用 `validate_url` 校验；创建 `AnalysisRow(status="queued")`，`row.job_id = enqueue(session, "analyze_site", f"analysis/{id}")`。
- `adopt_analysis`：
  - 读取 `analysis.result` 构造 `Candidate`。
  - 解析目标应用；URL 分析无应用时必须传 `app_key`，否则 `AnalysisConflict`。
  - 下载域检查：`registrable_domain(urlsplit(download_url).hostname)`，不在 `official_hosts` 且未 `allow_host` → `AnalysisConflict("download host not allowed")`；`allow_host=True` 时追加并审计。
  - `mode="manual_verify"` 要求 note，`hits=settings.consecutive_hits_required`；其余 `hits=1`。
  - `previous_version` 取最近已发布 release。
  - `evaluate`；`mode="force"` 只允许 `persist=True and publish=False`；`mode="publish"` 要求 `publish=True`；`mode="save"` 允许 `persist=True` 但写未发布。
  - `upsert_release` + `published` 控制；`publish_catalog` 仅在发布时调用。
  - 更新 `AnalysisRow.status`/`adopted_mode`/`updated_at`；写审计。
- `reject_analysis`：仅 `parsed`/`saved` 可拒绝；写审计。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_analysis_service.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/models.py server/app/management/analysis.py server/tests/test_analysis_service.py
git commit -m "feat(management): add analysis adoption contract"
```

---

### Task 10: 分析任务与 worker 热加载

**Files:**
- Modify: `server/app/pipeline.py`
- Modify: `server/app/worker.py`
- Modify: `server/app/management/router.py`（分析端点）
- Test: `server/tests/test_analysis_job.py`

**Interfaces:**
- Consumes: Task 9 service, `Deps`, `extract_release`, `discover`。
- Produces:
  - `handle_job` 支持 `analyze_site`。
  - `_analyze_site(session, job, deps) -> None`
  - `worker._reload_if_needed(session, env, deps, limiter, version) -> tuple[Deps, JobRateLimiter, int]`
  - `GET /management/api/analyses`、`POST /analyses`、`GET /analyses/{id}`、`POST /analyses/{id}/adopt`、`POST /analyses/{id}/reject`。

- [ ] **Step 1: 写失败测试**

Create `server/tests/test_analysis_job.py`：
- 用 `FakeCrawler`/`FakeLlm` 构造 `Deps`，创建 `AnalysisRow(status="queued")` 和对应 `JobRow(type="analyze_site")`；调用 `handle_job` 后状态 `parsed`，`result.version`/`confidence` 有值。
- `extract_release` 抛异常时，job 失败，analysis `error` 非空；重试期间状态回到 `queued`（用 `fail` 的逻辑断言）。
- `_reload_if_needed`：monkeypatch `load_effective_settings` 返回不同模型，断言 `build_deps` 被调用、旧 crawler `close()` 被调用、返回新版本。
- 分析端点：未登录 401；POST 创建返回 id；adopt 调用 service；reject 设置状态。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_analysis_job.py -q`
Expected: FAIL.

- [ ] **Step 3: 实现**

`pipeline.py`：
- `handle_job` 增加 `elif job.type == "analyze_site": _analyze_site(session, job, deps)`。
- `_analyze_site`：解析 `job.key` 的 `analysis/{id}`；加载行；`status="running"`；按 `target_type` 选 `PlaywrightCrawler`（app）或 `StaticCrawler`（url）；调用 `extract_release`；`record_evidence`；用 `evaluate` 生成 gate 预览；写 `result`；`status="parsed"`；异常写 `error` 并重新抛出交给 `handle_job` 的失败逻辑。

`worker.py`：
- 主循环每轮 `session` 内调用 `get_runtime_version`；与本地 `version` 不同则 `load_effective_settings`、`build_deps`、关闭旧 `deps.crawler`、重建 `JobRateLimiter`。
- `processed % 20` 的 `purge_evidence` 使用新 settings。

`router.py`：分析端点调用 Task 9 服务。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_analysis_job.py tests\test_analysis_service.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/pipeline.py server/app/worker.py server/app/management/router.py server/tests/test_analysis_job.py
git commit -m "feat(management): add analysis job and worker reload"
```

---

### Task 11: 公开提交接口读取运行时配置

**Files:**
- Modify: `server/app/api.py`
- Test: `server/tests/test_api.py`（追加）或 `server/tests/test_public_runtime_config.py`

**Interfaces:**
- Consumes: `RuntimeSettingsCache`。
- Produces: `/api/site-requests` 使用生效配置的 `site_request_rate_limit`、`site_request_max_pending`。

- [ ] **Step 1: 写失败测试**

新增测试：
- 设置 `runtime_settings.site_request_rate_limit=1`，同一 IP 连续提交两次，第二次 429。
- 设置 `site_request_max_pending=0`，提交返回 503。
- 恢复默认后可用。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_public_runtime_config.py -q`
Expected: FAIL（仍读 env）。

- [ ] **Step 3: 实现**

在 `build_router` 闭包创建 `runtime_cache = RuntimeSettingsCache(ttl_s=5)`；`submit_site_request` 中 `cfg = runtime_cache.get(session, get_settings())`。其他逻辑不变。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_public_runtime_config.py tests\test_api.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/api.py server/tests/test_public_runtime_config.py
git commit -m "feat(management): apply runtime limits to public submissions"
```

---

### Task 12: 管理台 SvelteKit 脚手架、登录与仪表盘

**Files:**
- Create: `management/package.json`
- Create: `management/svelte.config.js`
- Create: `management/vite.config.js`
- Create: `management/tsconfig.json`
- Create: `management/src/app.html`
- Create: `management/src/app.css`
- Create: `management/src/routes/+layout.ts`
- Create: `management/src/routes/+layout.svelte`
- Create: `management/src/routes/login/+page.svelte`
- Create: `management/src/routes/+page.svelte`
- Create: `management/src/lib/api.ts`
- Create: `management/src/lib/types.ts`

**Interfaces:**
- Consumes: `/management/api/login`、`/session`、`/dashboard`。
- Produces: `api<T>(path, init?)`、`login(password)`、`logout()`、`getSession()`；登录后布局重定向。

- [ ] **Step 1: 写脚手架与最小页面**

`package.json` 脚本：`dev`、`build`、`check`；依赖与 `client/package.json` 同版本范围。
`svelte.config.js`：`adapter({fallback: "index.html"})`，`kit.paths.base = "/management"`。
`vite.config.js`：`sveltekit()`，`server.port=1430`，`server.proxy["/management/api"]="http://127.0.0.1:8000"`。
`+layout.ts`：`export const ssr = false; export const prerender = false;`。
`api.ts`：`credentials:"same-origin"`；非 GET 从会话缓存取 CSRF 并加 `X-CSRF-Token`；401 时跳转 `/management/login`。
`+layout.svelte`：侧边栏（仪表盘、收录、分析、提交、任务、发布、维护、设置、审计）+ 退出。
`login/+page.svelte`：密码输入，成功跳 `/management/`。
`+page.svelte`：读取 `/dashboard`，显示卡片与最近任务/发布。

- [ ] **Step 2: 安装与检查**

Run: `cd management; npm install; npm run check; npm run build`
Expected: `check` 0 errors；`build` 输出 `management/build/index.html`。

- [ ] **Step 3: 手工验证（可先跳过登录后端）**

Run: `cd management; npm run dev`
Open `http://127.0.0.1:1430/management/`，确认登录页与布局渲染。

- [ ] **Step 4: 提交**

```bash
git add management
git commit -m "feat(management): scaffold management SPA with login and dashboard"
```

---

### Task 13: 收录与应用详情、AI 分析页面

**Files:**
- Create: `management/src/routes/apps/+page.svelte`
- Create: `management/src/routes/apps/[key]/+page.svelte`
- Create: `management/src/routes/analyses/+page.svelte`
- Create: `management/src/routes/analyses/[id]/+page.svelte`
- Create: `management/src/lib/components/StatusBadge.svelte`
- Create: `management/src/lib/components/JsonEditor.svelte`

**Interfaces:**
- Consumes: `/apps`、`/apps/{key}`、`/apps/{key}/override`、`/apps/{key}/refresh`、`/apps/{key}/hash`、`/analyses`、`/analyses/{id}/adopt|reject`。
- Produces: 列表筛选、详情、覆盖编辑、AI 分析新建/预览/采纳。

- [ ] **Step 1: 实现页面**

- 收录列表：搜索、状态筛选、分页、状态徽章、行点击进详情。
- 详情：字段、覆盖 JSON 编辑器（提交前 `JSON.parse` 校验）、release 历史、证据链接、刷新/回填/分析按钮。
- 分析列表：状态筛选、新建（应用或 URL）。
- 分析详情：结果卡片、gate 原因列表、证据引用、采纳选项（发布/仅保存/人工确认/强制）与 `allow_host` 勾选；`persist=False` 时禁用强制并显示原因。

- [ ] **Step 2: 检查与构建**

Run: `cd management; npm run check; npm run build`
Expected: 0 errors，构建成功。

- [ ] **Step 3: 提交**

```bash
git add management
git commit -m "feat(management): add apps and analysis pages"
```

---

### Task 14: 用户提交、任务、发布、维护、设置、审计页面

**Files:**
- Create: `management/src/routes/site-requests/+page.svelte`
- Create: `management/src/routes/jobs/+page.svelte`
- Create: `management/src/routes/jobs/[id]/+page.svelte`
- Create: `management/src/routes/publish/+page.svelte`
- Create: `management/src/routes/maintenance/+page.svelte`
- Create: `management/src/routes/settings/+page.svelte`
- Create: `management/src/routes/audit/+page.svelte`

**Interfaces:**
- Consumes: Task 5–8 的管理接口。
- Produces: 剩余功能页。

- [ ] **Step 1: 实现页面**

- 提交：状态筛选、批准/拒绝 + note。
- 任务：状态/类型筛选、详情、证据预览/下载。
- 发布：记录表、立即发布（force + note）、当前版本。
- 维护：清理证据/旧版本/任务/审计表单，二次确认，存储统计。
- 设置：LLM/Search/阈值/限流/保留期表单；密钥字段显示“已配置”并提供“替换”；测试连接按钮。
- 审计：列表与 action/key 筛选。

- [ ] **Step 2: 检查与构建**

Run: `cd management; npm run check; npm run build`
Expected: 0 errors，构建成功。

- [ ] **Step 3: 提交**

```bash
git add management
git commit -m "feat(management): add remaining management pages"
```

---

### Task 15: 静态托管、Dockerfile 与 Compose

**Files:**
- Create: `server/app/management/static.py`
- Modify: `server/app/main.py`
- Modify: `server/Dockerfile`
- Modify: `deploy/docker-compose.yml`
- Modify: `deploy/.env.example`
- Modify: `.gitignore`
- Create: `.dockerignore`
- Test: `server/tests/test_management_static.py`
- Test: `server/tests/test_deploy_compose.py`

**Interfaces:**
- Consumes: `management/build`。
- Produces:
  - `mount_management(app: FastAPI, dist_dir: Path) -> None`
  - `SPAStaticFiles`：`/management/api` 不走静态回退；其他未知路径返回 `index.html`。
  - API 镜像包含 `/srv/app/management_dist`。

- [ ] **Step 1: 写失败测试**

- `test_management_static.py`：构造临时 `dist/index.html`，`create_app(..., management_dist=tmp)`；`GET /management/anything` 返回 HTML；`GET /management/api/session` 仍 401 而不是 HTML。
- `test_deploy_compose.py` 追加：api env 含 `MANAGEMENT_UI_PASSWORD_HASH`、`SESSION_SECRET`、`CONFIG_SECRET`；worker env 含 `CONFIG_SECRET`。

- [ ] **Step 2: 运行确认失败**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_static.py tests\test_deploy_compose.py -q`
Expected: FAIL.

- [ ] **Step 3: 实现**

`static.py`：`SPAStaticFiles(StaticFiles)` 覆盖 `get_response`；404 且 path 不以 `api/` 开头时返回 `index.html`。
`main.py`：`create_app(..., management_dist: str | Path | None = None)`；缺省为 `Path(__file__).parent / "management_dist"`；在 `include_router` 之后 `mount_management(app, dist)`；dist 不存在时跳过。
`Dockerfile`：
```dockerfile
FROM node:22-slim AS management
WORKDIR /src
COPY management/package*.json ./
RUN npm ci
COPY management/ ./
RUN npm run build

FROM python:3.12-slim AS base
...
COPY --from=management /src/build ./management_dist
```
注意 `COPY server/app ./app` 之后再复制 `management_dist` 到 `/srv/app/management_dist`。
`docker-compose.yml`：
- api env 加 `MANAGEMENT_UI_PASSWORD_HASH`、`SESSION_SECRET`、`CONFIG_SECRET`。
- worker env 加 `CONFIG_SECRET`。
`deploy/.env.example` 加三项并注明生成方式。
`.gitignore` 加 `management/.svelte-kit/`、`management/build/`。
`.dockerignore` 至少包含 `.git`、`.superpowers`、`build`、`client/node_modules`、`client/src-tauri/target`、`management/node_modules`、`management/.svelte-kit`、`management/build`、`server/.venv`、`**/__pycache__`。

- [ ] **Step 4: 运行通过**

Run: `server\.venv\Scripts\python -m pytest tests\test_management_static.py tests\test_deploy_compose.py -q`
Expected: PASS.

- [ ] **Step 5: 提交**

```bash
git add server/app/management/static.py server/app/main.py server/Dockerfile deploy/docker-compose.yml deploy/.env.example .gitignore server/tests/test_management_static.py server/tests/test_deploy_compose.py
git commit -m "feat(management): serve SPA from API container"
```

---

### Task 16: 1Panel 反代、文档与端到端验收

**Files:**
- Create: `scripts/hash_management_password.py`
- Modify: `docs/运维手册.md`
- Modify: `docs/发布手册.md`（如涉及部署步骤）
- Modify: `README.md`（如列出服务地址）
- Manual: 1Panel `apps.mibcxb.org` 站点反代

**Interfaces:**
- Consumes: 全部前述任务。
- Produces: 可登录的 `https://apps.mibcxb.org/management/`。

- [ ] **Step 1: 密码哈希脚本**

`scripts/hash_management_password.py`：命令行读取密码（`getpass`），输出 `scrypt$...`；不写入文件、不打印密码。文档写明：
`server\.venv\Scripts\python scripts\hash_management_password.py`。

- [ ] **Step 2: 更新文档**

`docs/运维手册.md` 增加：
- `/management/` 地址、登录方式、环境变量。
- 1Panel 反代片段（Spec §11.3）。
- 配置热加载、密钥备份（`CONFIG_SECRET` 丢失需重填）。
- 维护页与 AI 分析的使用说明。

- [ ] **Step 3: 部署**

在服务器：
1. 生成 `MANAGEMENT_UI_PASSWORD_HASH`、`SESSION_SECRET`、`CONFIG_SECRET` 写入 `deploy/.env`。
2. `docker compose --env-file deploy/.env -f deploy/docker-compose.yml build api worker scheduler`
3. `docker compose ... up -d`
4. 1Panel `apps.mibcxb.org` 增加 `/management/` 反代（Spec §11.3），重载 OpenResty。
5. 访问 `https://apps.mibcxb.org/management/` 登录。

- [ ] **Step 4: 端到端验收**

Run:
```powershell
curl.exe -fsS https://apps.mibcxb.org/current/index.json | Select-Object -First 1
curl.exe -fsS https://apps.mibcxb.org/winapp-api/healthz
curl.exe -sS -o NUL -w "%{http_code}`n" https://apps.mibcxb.org/management/
curl.exe -sS -o NUL -w "%{http_code}`n" https://apps.mibcxb.org/management/api/session
```
Expected: 目录 200、healthz 200、管理页 200（HTML）、未登录 session 401。

手工检查：
- 登录、仪表盘数字、应用列表/详情、覆盖编辑。
- 配置 LLM/Search 并测试连接。
- 对一个应用跑 AI 分析，采纳并发布，验证目录签名。
- 清理证据/旧版本，确认 `current` 未受影响。
- 刷新深链接 `/management/apps/xxx` 返回页面而非 404。

- [ ] **Step 5: 提交**

```bash
git add scripts/hash_management_password.py docs/运维手册.md docs/发布手册.md README.md
git commit -m "docs: document management console deployment"
```
