# 会话交接（Plan 2 进行中）

> 新会话从这里恢复。先读本文件，再读计划与 ledger；不要重做已完成任务。

## 快速状态

| 项 | 值 |
|---|---|
| 仓库 | `D:\dev\Projects\winapp-updater` |
| 分支 | `feat/winapp-updater` |
| HEAD | `f24eb8b` |
| 已完成 | Plan 1 全部 6 个任务（含最终审查修复）；Plan 2 Task 1–3 |
| 下一步 | Plan 2 **Task 4：搜索适配器与官网定位评分** |
| 服务端测试 | `85 passed, 1 deselected`（Postgres 集成延后） |
| 未验证 | Docker/compose、GitHub Actions（无 remote） |

## 必读文件（按顺序）

1. `docs/详细设计说明书.md`（v1.0）
2. `docs/superpowers/plans/2026-11-18-02-server-pipeline.md`（当前计划）
3. `.superpowers/sdd/2026-11-18-02-server-pipeline/progress.md`（ledger：已完成任务、裁决、预检表、遗留项）
4. `docs/superpowers/plans/2026-11-18-01-execution-log.md`（Plan 1 结果与移交给 Plan 2 的事项）
5. 任务 brief：`.superpowers/sdd/2026-11-18-02-server-pipeline/task-N-brief.md`（N=4..12，已生成）

## 执行方式（沿用）

使用 `superpowers:subagent-driven-development`：

- 每个任务派一个实现子代理，只给它 brief 路径 + 上下文 + 报告路径；禁止它派子代理。
- 实现后生成 review package（本机无 bash 版脚本，用 PowerShell 拼 `git log --oneline BASE..HEAD` + `git diff --stat` + `git diff -U10` 到 workspace 文件），派任务审查子代理（spec + quality）。
- 有 Critical/Important → 修复轮：优先 resume 原实现者；每轮后派 scoped re-review。Minor 记入 ledger 延后。
- 全计划完成后做整支最终审查；一次修复波 + 一次复审。

## 环境事实（重要）

- **Smart App Control 已由用户关闭**；默认 `cargo` target（D:）可用。不要再使用 `CARGO_TARGET_DIR` 方案，也不要改安全策略。
- **Docker 未安装**：不要运行 `docker compose`；Postgres 集成测试（`-m integration` 中需要 `DATABASE_URL` 的用例）延后。sqlite 单测是门禁。
- Python：服务端 venv 为 `server/.venv`（Python 3.12）。命令示例（workdir `server`）：
  - `.venv\Scripts\python -m pytest -v -m "not integration"`
  - `.venv\Scripts\ruff check app tests ..\scripts`
  - `.venv\Scripts\ruff format --check app tests ..\scripts`
- 客户端（workdir `client/src-tauri`）：`cargo fmt --check`、`cargo clippy -- -D warnings`、`cargo test` 均可直接跑（SAC 已关）。
- PowerShell 禁止 `npm.ps1`：用 `cmd /c "npm run build"`（workdir `client`）。
- 服务端依赖已装（含 tldextract，使用内置快照且 `suffix_list_urls=()`，离线）。
- 尚无 git remote；不要 push。

## 已完成任务与提交

Plan 1（1b417cb → 04bc8aa）：见 `2026-11-18-01-execution-log.md`。

Plan 2：
- Task 1：`a3611e3` + `0cb83e7`（config/db/models/seed loader；补齐 SIGNING_KEY_PATH/MAX_JOBS_PER_MINUTE/EVIDENCE_RETENTION_DAYS；种子显式 null 才清空信任数据）
- Task 2：`8961c28` + `5a29bef`（队列；sqlite attempts 与 PG 对齐；部分唯一索引防并发重复入队）
- Task 3：`5448961` + `f24eb8b`（URL/SSRF；IPv4-mapped/6to4/NAT64 拦截；**固定已验证 IP + Host/SNI 保持 TLS 校验**；5 跳重定向边界）

## 当前裁决与遗留

- Docker/Postgres/compose 运行时验证延期。
- Task 2 的部分唯一索引需要迁移才能作用于已存在数据库（当前 `create_all` 只建新表）。
- Task 3 遗留低风险：IPv4-compatible `::/96`、NAT64 local-use、Teredo 未列入；单地址 pin 无回退；同 IP 多别名的连接池 TLS 复用。
- Plan 1 遗留小项见 Plan 1 执行记录；不阻塞。
- **Plan 2 Task 12 必须重新生成** `shared/fixtures/catalog-signed`（50 条种子后），否则 Plan 1 的 seed→fixture 回归测试会失败。
- **Plan 2 Docker 镜像**需按计划补 `COPY shared/schema`、`seeds`、`overrides` 与 `SCHEMA_DIR` 环境变量。

## 新会话开场建议

```
继续 winapp-updater，使用 superpowers:subagent-driven-development。
先读 docs/superpowers/plans/2026-11-18-session-handoff.md 与
.superpowers/sdd/2026-11-18-02-server-pipeline/progress.md，
从 Plan 2 Task 4 开始，brief 在
.superpowers/sdd/2026-11-18-02-server-pipeline/task-4-brief.md。
环境：SAC 已关、无 Docker、Python 3.12 venv、cargo 默认 target 可用、
npm 用 cmd /c。
```
