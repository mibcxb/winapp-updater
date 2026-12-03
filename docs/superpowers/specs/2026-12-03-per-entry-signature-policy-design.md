# 按条目数字签名策略设计（2026-12-03）

## 目标

让目录条目的 `signature_required` 在全局开关开启时仍有实际作用：官方安装包确实未签名时（如 7-Zip），管理员可标记该条目豁免强制验签，客户端仍用 SHA-256 保证完整性，用户无需关闭全局签名校验。

## 非目标

- 不改变目录签名（Ed25519）与 HTTPS/host 白名单规则。
- 不允许用户对单个应用临时“仍要安装”；豁免只能来自已签名目录。
- 不改变全局关闭签名校验时的现有行为。
- 不修改目录 schema；`signature_required` 仍是布尔字段。

## 现状

- 客户端在两处用 `settings.require_signature || entry.download.signature_required` 判断是否验签，导致全局开启时条目 `false` 无效。
- 服务端新建目录与 release 时写死 `signature_required=true`；管理员 override 可把 `download.signature_required` 改为 `false`。
- 现有文档要求“签名失败即删除、无绕过”，本次调整需要同步文档与验收用例。

## 方案

| 方案 | 语义 | 取舍 |
|---|---|---|
| A. 目录优先 | 条目 `true` 必验，`false` 跳过；全局开关只作缺省值 | 全局开关基本失效 |
| B. 全局主开关 + 条目豁免 | 全局开且条目要求时才强制验签；条目 `false` 表示官方包未签名，允许豁免 | 保留用户总开关，目录可声明例外；需补哈希护栏 |
| C. 三态策略 | `required / optional / none` | 最精确，但要改 schema、构建、类型与兼容，代价最大 |

**已选 B。**

## 规则

1. 生效条件：`settings.require_signature && entry.download.signature_required` 时才要求 Authenticode 验签。
2. 全局关闭：完全跳过签名校验，行为与现在一致。
3. 条目豁免（全局开 + `signature_required=false`）：
   - 必须提供 `sha256`，否则拒绝直链下载，返回 `E_DOWNLOAD_UNVERIFIED`，提示“打开官网”。
   - 下载后仍校验 size（有则比）与 SHA-256；跳过 PowerShell Authenticode 检查。
   - 若条目配置了 `signer_subjects`，视为目录仍要求签名，按第 1 条严格校验，避免豁免与签名主体约束冲突。
4. 条目要求（全局开 + `signature_required=true`）：沿用现有严格校验与证书主体比对，失败删除文件。
5. 安装前复验使用同一规则；size/SHA-256 复验不变。
6. 策略判断抽成纯函数，下载与安装共用，避免两处逻辑漂移。

## 客户端界面

- 设置项文案改为“校验目录要求的数字签名”，并补充说明：目录标记为未签名的官方安装包不会强制验签，但必须通过 SHA-256；缺少 SHA-256 时不允许直链下载。
- 对 `signature_required=false` 的应用显示“官方未签名”标签，让用户在安装前知情。

## 服务端

- 不新增迁移。
- override 校验增加类型检查：`download.signature_required` 必须是布尔值。
- 运维文档补充把某条目标记为未签名的 override 示例；发布检查表增加“豁免条目必须有 SHA-256”的检查项。

## 测试

- 纯函数单元测试覆盖：全局开/关 × 条目 true/false × 有无 SHA-256 × 有无 `signer_subjects`。
- 下载命令测试：豁免且无哈希时拒绝；豁免且有哈希时正常下载。
- 服务端测试：override 接受布尔 `false`，拒绝非布尔值；构建出的目录保留该字段。
- 手工验收：全局开启时 7-Zip 可下载并通过哈希校验；Git/Chrome 仍要求签名。

## 文档

- 更新 `docs/详细设计说明书.md` 的 5.7、5.8、5.9 与风险表。
- 更新 `docs/运维手册.md` 的 override 操作说明。
- 更新 `docs/验收清单.md`、`docs/发布检查表.md` 对未签名包的预期。
