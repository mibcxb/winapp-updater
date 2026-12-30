# 安全政策 / Security Policy

**语言 / Language:** 中文 · [English Summary](#english-summary)

## 支持的版本

| 版本 | 支持状态 |
|---|---|
| 1.0.0 | 支持（当前发布版本；1.1.0 合规与发布可信加固提交已合并入 `master` 并推送，版本号仍保持 1.0.0；GitHub Release v1.0.0 资产已于 2026-12-30 更新为 1.0.0 重编构建，tag v1.0.0 仍为 `61df524` 未移动，未新建 tag/Release） |
| 更早版本 | 不支持，请升级到 1.0.0 |

## 报告漏洞

- 请优先使用 GitHub 仓库 `https://github.com/mibcxb/winapp-updater` 的 **Security → Report a vulnerability**（GitHub 私密漏洞报告 / GitHub Security Advisory）私下提交漏洞细节。
- 不要在公开 issue、讨论区或 Pull Request 中披露尚未修复的漏洞细节、利用代码或敏感数据。
- 报告中请尽量包含：受影响版本/提交、复现步骤或概念验证、影响范围、建议修复方向；如涉及密钥或凭据泄露，请只说明泄露类型与位置，不要粘贴真实密钥内容。
- 如果仓库暂时无法使用私密漏洞报告，可先提交一个不含漏洞细节的简短 issue，请维护者建立私下沟通渠道。

## 安全模型摘要

Winapp Updater 的信任边界从“目录签名”到“下载校验”再到“发布链路”分层设计：

- **目录签名与公钥**：目录 `index.json` 与每个 shard 都使用 Ed25519 签名；客户端只内置公钥 keyring（`client/src-tauri/keys.dev.json` 用于开发/测试）。`release.yml` 要求 `secrets.CATALOG_KEYRING_JSON` 非空并写入 `client/src-tauri/keys.prod.json`；release 构建的 `build.rs` 强制要求该文件存在、为完整非空公钥条目数组，并拒绝 `test-` 前缀 `key_id` 或内置测试公钥，因此不合规密钥会导致 release 构建失败（CI 未在写入前单独校验密钥内容）。客户端按 `key_id` 选择公钥并严格验签。
- **目录新鲜度与回滚保护**：客户端在应用数据目录维护独立于缓存目录的持久防回滚锚 `catalog_anchor.json`，按规范化目录 URL 隔离，记录已接受的最大 `generated_at`；仅在索引和全部分片验签通过后原子更新。清空目录缓存或切换 `catalog_url` 不会清除已有 URL 的锚；锚文件损坏、schema 不支持或条目非法时 fail-closed；`record_anchor` 在进程内串行化并拒绝降级。
- **目录地址**：`catalog_url` 在保存设置、加载目录和拉取目录前强制校验，必须是合法 HTTPS URL 且指向 `/index.json`；仅允许精确回环主机（`localhost`、`127.0.0.0/8`、`::1`）使用本地 HTTP 开发例外；禁止 userinfo、query、fragment 和伪装主机。
- **下载校验**：下载地址必须为 HTTPS（仅本机回环测试例外），域名受目录 `allowed_hosts` 白名单约束，禁止 userinfo、非 443 端口、公网 IP 字面量和越界重定向；目录提供 SHA-256 时校验完整哈希与大小；按策略调用 Windows Authenticode 校验并要求签名有效；签名主体校验使用精确 X.500 字段匹配（裸期望值只匹配 `O=` 组织名，显式 `TYPE=value` 只匹配指定属性），不再使用子串匹配。校验失败会删除已下载文件。
- **发布与更新链路**：发布者使用代码签名证书签名安装包与便携版内 EXE；GitHub Actions 发布流水线固定发布者证书指纹 `3731ECF94DFD8EEC367B484BC4F75E38855830B9`，导入 PFX 后断言一致，缺失或不匹配时拒绝发布；工作流最小权限、`persist-credentials: false`、Actions 固定到完整 commit SHA；`SHA256SUMS.txt` 覆盖 Release 资产；发布前运行客户端 e2e 与服务端单元/Postgres/Playwright 门禁。
- **部署与一致性复核**：`scripts/deploy-download.ps1` 上传前强制调用验签脚本（固定发布者指纹；`-AllowSelfSigned` 仅放宽证书链不受信任，不跳过签名、指纹或时间戳校验），事务式暂存/备份/回滚，远端临时目录位于 webroot 之外（自定义 `-RemoteTempDir` 位于 `RemoteSiteRoot` 内时直接报错拒绝），缺站点仓库默认失败。`scripts/verify_release_consistency.py` 可核对 GitHub Release、`SHA256SUMS.txt`、站点 `release.json` 与下载页面的文件名、哈希、大小、tag 版本和必需资产集合。

## 密钥与 Secret 原则

- 不把私钥、PFX/P12、PEM、证书密码、`deploy/.env`、真实 `SIGNING_KEY_B64`、`ADMIN_TOKEN`、LLM/Search API key、`keys.prod.json` 等提交到仓库或发布到公开页面；`.gitignore` 已覆盖常见密钥与本地运行数据。
- 生产目录签名私钥、PFX、部署 `.env` 和 SSH 密钥应保存在受控/离线位置并做好备份；CI 使用仓库 Secrets 注入，不写入日志。
- 公开仓库只包含公钥、测试密钥与空值示例；GitHub Actions 的发布者指纹是公开信息，不是 secret。
- 发现密钥泄露时应立即停止使用、吊销/轮换相关证书或密钥，并通过 GitHub 私密漏洞报告通知维护者。

## 已知边界与后续事项

- **自签名证书信任提示**：当前发布者证书为自签名，未导入受信任根的用户机器仍会看到未知发布者/SmartScreen 提示；`-AllowSelfSigned` 只用于构建/校验脚本中放宽证书链不受信任判断，仍强制要求有效签名、时间戳和指纹匹配。
- **首次运行 TOFU**：防回滚锚在首次成功拉取并验签后建立基线；首次运行前或升级到带锚版本前没有历史锚可比较。锚文件位于当前用户应用数据目录，若被本机高权限或同用户恶意进程删除，会回到首次运行语义（存在但损坏的锚会 fail-closed）。按目录 URL 隔离意味着新 URL 的首次运行同样是 TOFU，但不会削弱已访问过的旧 URL 的锚。
- **本地回环例外**：HTTP 回环地址仅用于本地开发/测试；release 构建的 `build.rs` 要求 `WINAPP_CATALOG_URL` 以 `https://` 开头，运行时 `save_settings`、`load_catalog`、`check_updates` 与 `fetch_catalog` 还会通过 `validate_catalog_url` 再次强制 HTTPS（仅精确回环主机例外），并要求路径以 `/index.json` 结尾、禁止 userinfo/query/fragment。
- **服务端边界**：API 根地址默认 `http://localhost:8000` 仅用于本机开发；生产必须通过 HTTPS 反向代理/CDN 暴露服务端，不要直接暴露 API 8000 端口；管理台依赖管理员口令哈希、会话密钥与 CSRF 保护，生产需正确配置 `deploy/.env`。
- **已发布版本与 tag**：`v1.0.0` tag 保持 `61df524` 未移动，未新建 tag/Release；加固提交已 fast-forward 合并入 `master` 并推送（`feat/1.1.0-hardening` 分支已合并），版本号保持 1.0.0。GitHub Release v1.0.0（id 487555945）资产已于 2026-12-30 更新为签名重编的 1.0.0 新构建（setup/portable/notices/SHA256SUMS），并与 apps.mibcxb.org 线上 `release.json`、下载页交叉核对一致；`verify_release_consistency.py --tag v1.0.0` PASS 37/37，`verify-release.yml` 手动运行成功。真实 `release.yml` 新发布全流程与干净虚拟机人工验收仍待后续执行。
- **站点模板**：`apps.mibcxb.org` 的 `WinappUpdater/index.template.html` 中下载文件名硬编码为 1.0.0，不在本仓库范围；部署脚本会校验渲染结果并在不一致时失败，后续需在站点仓库跟进。
- **依赖与构建**：GitHub Actions 已固定到 commit SHA（`dtolnay/rust-toolchain` 因上游仅提供 `stable` 分支而固定到具体 commit，需要定期复核更新）；项目依赖版本仍使用语义化版本范围，尚未提供 SLSA/来源证明等供应链证明。

## English Summary

- **Supported version:** 1.0.0 (hardening commits have been merged into `master` and pushed while the version remains 1.0.0; GitHub Release v1.0.0 assets were updated on 2026-12-30 to the signed 1.0.0 rebuild, with tag v1.0.0 still at `61df524` and no new tag/Release created).
- **Reporting:** Please use GitHub private vulnerability reporting / GitHub Security Advisory in `https://github.com/mibcxb/winapp-updater` (Security → Report a vulnerability). Do not open public issues containing unfixed vulnerability details, exploits, or secrets. No maintainer email address is published; do not send secrets in reports.
- **Security model:** Ed25519-signed catalog index/shards verified with built-in public keyrings (release builds require the production `keys.prod.json` and reject test keys at compile time); HTTPS-only `catalog_url` enforced by build-time `https://` check and runtime validation (loopback HTTP exception for local development only); persistent per-catalog-URL rollback anchor outside the disposable cache, fail-closed on corruption; downloads restricted to HTTPS + allowlisted hosts with SHA-256/size and Authenticode verification using exact X.500 subject-field matching (bare expectations match only `O`); signed Windows releases with pinned publisher thumbprint `3731ECF94DFD8EEC367B484BC4F75E38855830B9`, least-privilege CI with SHA-pinned actions, and release/deploy consistency checks.
- **Secrets:** Never commit private keys, PFX/PEM files, passwords, `.env` files, tokens, API keys, or production keyrings. Use repository Secrets for CI and keep production signing keys offline/controlled.
- **Known boundaries:** Self-signed publisher certificates still trigger unknown-publisher/SmartScreen warnings unless the user trusts the certificate; `-AllowSelfSigned` only relaxes certificate-chain trust in build/verification scripts. Rollback protection uses trust-on-first-use for a new catalog URL or before the first anchored fetch, and a deleted local anchor file resets that user's baseline. Tag `v1.0.0` remains at `61df524` (unmoved) and no new tag/Release was created; Release v1.0.0 assets were updated to the signed 1.0.0 rebuild on 2026-12-30 and are verified consistent with the download site. A full new `release.yml` release run and clean-VM manual UI acceptance remain pending.
