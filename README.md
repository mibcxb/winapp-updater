# winapp-updater

[中文](#中文) · [English](#english)

## 中文

Windows 应用更新检查器：扫描本机已安装的第三方应用，通过服务端 AI 维护的官方应用目录比对版本，在官方来源下载安装包并校验后安装。

### 文档

- 文档索引：[`docs/README.md`](docs/README.md)
- 详细设计：[`docs/详细设计说明书.md`](docs/详细设计说明书.md)
- 设计决策记录：[`docs/superpowers/specs/2026-11-18-winapp-updater-design.md`](docs/superpowers/specs/2026-11-18-winapp-updater-design.md)
- 代理与官网提交补充设计：[`docs/superpowers/specs/2026-11-20-proxy-and-site-submissions-design.md`](docs/superpowers/specs/2026-11-20-proxy-and-site-submissions-design.md)
- 发布：[`docs/发布手册.md`](docs/发布手册.md) · [`docs/发布检查表.md`](docs/发布检查表.md)
- 运维：[`docs/运维手册.md`](docs/运维手册.md)
- 验收：[`docs/验收清单.md`](docs/验收清单.md) · [`docs/验收记录.md`](docs/验收记录.md)
- 代码签名与自签名：[`docs/代码签名.md`](docs/代码签名.md)
- 英文文档索引：[`docs/en/README.md`](docs/en/README.md)
- 实现计划：
  - [Plan 1 基础与契约](docs/superpowers/plans/2026-11-18-01-foundation.md)
  - [Plan 2 服务端流水线](docs/superpowers/plans/2026-11-18-02-server-pipeline.md)
  - [Plan 3 Windows 客户端](docs/superpowers/plans/2026-11-18-03-client-desktop.md)
  - [Plan 4 集成、硬化与发布](docs/superpowers/plans/2026-11-18-04-integration-release.md)

### 自签名

开源用户可以使用自己的代码签名证书构建安装包，也可以生成自己的目录签名密钥。详细步骤见 [`docs/代码签名.md`](docs/代码签名.md)。

### 服务地址

- 站点首页：<https://apps.mibcxb.org/>
- 应用主页：<https://apps.mibcxb.org/WinappUpdater/>
- 下载区：<https://apps.mibcxb.org/WinappUpdater/#download>（旧链接 `/download/` 会自动跳转）
- 已收录应用：<https://apps.mibcxb.org/apps/>
- 支持项目：<https://apps.mibcxb.org/donate/>
- 目录：<https://apps.mibcxb.org/current/index.json>
- 客户端 API：<https://apps.mibcxb.org/winapp-api>
- 管理台：<https://apps.mibcxb.org/management/>（部署/验证见[运维手册](docs/运维手册.md#9-管理台management)）

### 结构

```
client/   Tauri 2 + Rust + Svelte/TS 桌面客户端
server/   FastAPI 服务端（发现/抓取/抽取/闸门/发布）
shared/   目录 JSON Schema 与测试 fixture
deploy/   docker-compose 与静态托管配置
scripts/  密钥生成、假站点、本地发布工具
```

### 状态

M1–M3 已实现（服务端 AI 流水线 + Tauri 客户端闭环），M4 部分硬化已完成。服务端与客户端测试见 `server/tests` 与 `client/src-tauri/tests`；剩余验收项见 `docs/验收清单.md`。

### 许可证

本项目采用 **MIT OR Apache-2.0** 双许可，你可以任选其一：

- [MIT License](LICENSE-MIT)
- [Apache License 2.0](LICENSE-APACHE)

第三方组件及其许可证见 [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt)，完整许可证文本见 [`LICENSES/`](LICENSES/)。

### 支持项目

如果这个工具帮到了你，可以自愿通过微信、支付宝或 PayPal 支持维护。捐赠不会解锁功能，也不影响使用。

<https://apps.mibcxb.org/donate/>

## English

Windows app update checker: scans installed third-party apps, compares versions against an official app catalog maintained by the server-side AI pipeline, downloads installers from official sources, and verifies them before installation.

### Documentation

The detailed manuals and design documents are available in Chinese and English. Historical design records and implementation plans are currently in Chinese.

- Documentation index: [`docs/en/README.md`](docs/en/README.md)
- Detailed design: [`docs/en/detailed-design.md`](docs/en/detailed-design.md) · [中文](docs/详细设计说明书.md)
- Design decision records (Chinese): [`docs/superpowers/specs/2026-11-18-winapp-updater-design.md`](docs/superpowers/specs/2026-11-18-winapp-updater-design.md)
- Proxy and official-site submission design addendum (Chinese): [`docs/superpowers/specs/2026-11-20-proxy-and-site-submissions-design.md`](docs/superpowers/specs/2026-11-20-proxy-and-site-submissions-design.md)
- Release: [`docs/en/release-manual.md`](docs/en/release-manual.md) · [`docs/en/release-checklist.md`](docs/en/release-checklist.md)
- Operations: [`docs/en/operations-manual.md`](docs/en/operations-manual.md)
- Acceptance: [`docs/en/acceptance-checklist.md`](docs/en/acceptance-checklist.md) · [`docs/en/acceptance-record.md`](docs/en/acceptance-record.md)
- Code signing and self-signing: [`docs/en/code-signing.md`](docs/en/code-signing.md)
- Implementation plans (Chinese):
  - [Plan 1 Foundation and contracts](docs/superpowers/plans/2026-11-18-01-foundation.md)
  - [Plan 2 Server pipeline](docs/superpowers/plans/2026-11-18-02-server-pipeline.md)
  - [Plan 3 Windows client](docs/superpowers/plans/2026-11-18-03-client-desktop.md)
  - [Plan 4 Integration, hardening and release](docs/superpowers/plans/2026-11-18-04-integration-release.md)

### Self-signing

Open-source users can sign their own builds with a self-signed code-signing certificate and generate their own catalog signing keys. See [`docs/代码签名.md`](docs/代码签名.md) for the full procedure.

### Service endpoints

- Site homepage: <https://apps.mibcxb.org/>
- App homepage: <https://apps.mibcxb.org/WinappUpdater/>
- Download section: <https://apps.mibcxb.org/WinappUpdater/#download> (old `/download/` redirects there)
- Cataloged apps: <https://apps.mibcxb.org/apps/>
- Support: <https://apps.mibcxb.org/donate/>
- Catalog: <https://apps.mibcxb.org/current/index.json>
- Client API: <https://apps.mibcxb.org/winapp-api>
- Management console: <https://apps.mibcxb.org/management/> (deployment and verification: see the [operations manual](docs/运维手册.md#9-管理台management))

### Layout

```
client/   Tauri 2 + Rust + Svelte/TS desktop client
server/   FastAPI server (discovery, fetch, extract, gating, publish)
shared/   catalog JSON Schema and test fixtures
deploy/   docker-compose and static hosting configuration
scripts/  key generation, fake sites, local publishing tools
```

### Status

M1–M3 are implemented (server AI pipeline and the Tauri client loop), and M4 is partially hardened. Server and client tests live in `server/tests` and `client/src-tauri/tests`; remaining acceptance items are tracked in `docs/验收清单.md`.

### License

This project is dual-licensed under **MIT OR Apache-2.0**. You may choose either:

- [MIT License](LICENSE-MIT)
- [Apache License 2.0](LICENSE-APACHE)

Third-party components and their licenses are listed in [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt); full license texts are in [`LICENSES/`](LICENSES/).

### Support

If this tool saves you time, you can voluntarily support maintenance via WeChat Pay, Alipay or PayPal. Donations do not unlock features or affect usage.

<https://apps.mibcxb.org/donate/>
