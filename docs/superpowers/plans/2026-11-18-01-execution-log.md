# Plan 1 执行记录（Foundation）

- 计划：`docs/superpowers/plans/2026-11-18-01-foundation.md`
- 分支：`feat/winapp-updater`（基线 `1b417cb` → 完成 `68dc6de`）
- 执行方式：子代理逐任务实现 + 每任务独立审查 + 最终整支审查 + 一轮整体修复复审

## 提交

| 提交 | 内容 |
|---|---|
| `240706b` | 服务端骨架、healthz、Dockerfile、compose |
| `06f0dcb` | 修正 Dockerfile COPY 路径（repo 根构建上下文） |
| `4469630` | Tauri 2 + Svelte 客户端骨架 |
| `9cea411` | IPC 命令统一为 `app_info` |
| `1f7c7d7` | 目录 JSON Schema 与样例 fixture |
| `944f7df` | 规范化 JSON + Ed25519 签名库、密钥生成脚本 |
| `8f4805b` | 修复 ruff 门禁并加固验签（非字符串 key_id） |
| `6c4b0d8` | 种子 → 签名目录构建器、2 条种子、签名 fixture |
| `f9c9911` | 补齐种子归一化与多分片不变量测试 |
| `219cecf` | nginx 静态托管、烟测脚本、双端 CI |
| `68dc6de` | 最终审查修复：下载 host 白名单、PSL、密钥工具、种子校验、schema 耦合、NaN |

## 验证结果

- 服务端：`ruff check app tests ../scripts` 通过；`ruff format --check app tests ../scripts` 通过；`pytest -m "not integration"` **44 passed**（1 条 Starlette/httpx 弃用警告，第三方来源）。
- 客户端：`cargo fmt --check`、`cargo clippy -- -D warnings`、`cargo test` 通过；`npm run build` 通过。
- 目录产物：`build_catalog.py --test-key` 生成 index + 2 个分片；签名与 JSON Schema 校验通过；`smoke_catalog.py` 对本地静态服务输出 `ok: {'apps': 2, 'updatable': 0}`。
- 未验证：Docker/nginx 运行时（本机无 Docker）；GitHub Actions 实际运行（无 remote）。

## 裁决（Rulings）

1. 为满足子代理流程需要 BASE，提交设计与计划为 `1b417cb`（仅本地，未 push）。
2. 服务端虚拟环境使用 Python 3.12（`py -3.12`），即使本机默认为 3.14。
3. Docker 缺失：compose/nginx 运行时验证延期，烟测改用本地 `python -m http.server`；代价是静态配置在 Docker 主机上仍需一次运行验证。
4. Docker 构建上下文保持 repo 根，Dockerfile 使用 `server/...` 路径（Task 1 审查发现的 Critical）。
5. SAC（智能应用控制）最初为开启并拦截 D: 上的未签名 build script；用户关闭后默认 target 恢复正常。此前关于“盘符问题”的判断被更正，C: `CARGO_TARGET_DIR` 方案已废弃。
6. 客户端 IPC 命令统一命名为 `app_info`（brief 内部同时写了 `app_info_cmd`）。
7. 最终审查的 7 个 Important 全部修复后再合并；tldextract 使用内置快照且 `suffix_list_urls=()`，保证离线。
8. Plan 1 的 Docker 运行时验证保持未完成状态，作为 Plan 2 部署任务的输入。

## 延后 Minor（进入最终审查清单，不阻塞合并）

- 版本号在 `pyproject.toml` 与 `FastAPI(...)` 重复；无 lockfile（Python）/`.dockerignore`；容器以 root 运行。
- 客户端模板元数据仍为 `client`/`A Tauri App`；CSP 为 null；opener 插件超出最小骨架；无 `engines.node`；npm audit 告警。
- `sign.py` 重复排序；keygen 在 Windows 的 0600 仅尽力而为；`conftest.py` 插入的路径是 repo 根。
- 烟测只验索引未验分片；`static` 无 healthcheck；CI 未启用 `--locked`/缓存；smoke 未进 CI。
- schema：`arch` 未限定枚举、URL 允许 http；格式校验依赖可选库。
- seed→fixture 回归测试只比较 key/stats/shards，未比较完整 app 体。

## 移交 Plan 2 的事项

1. **Docker 镜像补齐**：`COPY shared/schema ./shared/schema`、`COPY server/seeds ./seeds`、`COPY server/overrides ./overrides`、`ENV SCHEMA_DIR=/srv/shared/schema`；`catalog_build.SCHEMA_DIR` 需读取该环境变量（已写入 Plan 2 文档）。
2. **50 条种子后重新生成** `shared/fixtures/catalog-signed`（`--test-key`），否则 Plan 1 的 seed→fixture 回归测试会过期失败。
3. 需要 Docker 主机完成 compose/nginx 运行时验证。
