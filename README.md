# winapp-updater

Windows 应用更新检查器：扫描本机已安装的第三方应用，通过服务端 AI 维护的官方应用目录比对版本，在官方来源下载安装包并校验后安装。

- 详细设计：[`docs/详细设计说明书.md`](docs/详细设计说明书.md)
- 设计决策记录：[`docs/superpowers/specs/2026-11-18-winapp-updater-design.md`](docs/superpowers/specs/2026-11-18-winapp-updater-design.md)
- 实现计划：
  - [Plan 1 基础与契约](docs/superpowers/plans/2026-11-18-01-foundation.md)
  - [Plan 2 服务端流水线](docs/superpowers/plans/2026-11-18-02-server-pipeline.md)
  - [Plan 3 Windows 客户端](docs/superpowers/plans/2026-11-18-03-client-desktop.md)
  - [Plan 4 集成、硬化与发布](docs/superpowers/plans/2026-11-18-04-integration-release.md)

## 结构

```
client/   Tauri 2 + Rust + Svelte/TS 桌面客户端
server/   FastAPI 服务端（发现/抓取/抽取/闸门/发布）
shared/   目录 JSON Schema 与测试 fixture
deploy/   docker-compose 与静态托管配置
scripts/  密钥生成、假站点、本地发布工具
```

## 状态

设计与契约阶段（未开始实现）。
