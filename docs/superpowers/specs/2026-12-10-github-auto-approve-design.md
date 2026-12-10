# GitHub 自动批准与内联审批设计

日期：2026-12-10

## 目标

1. 用户提交列表可直接点「批准」，不必展开详情。
2. 解析后发现应用托管在 GitHub Release 时，满足条件自动批准并触发刷新。

## 非目标

- 不自动发布。自动批准只创建/复用应用并排队抓取，发布仍由门控和连续命中决定。
- 不接入 GitHub API；只使用解析任务已经得到的 URL、版本和文件名。

## 自动批准条件

四条同时满足：

1. `source_url` 或提交 URL 的 host 是 `github.com`。
2. 从路径取出仓库名，例如 `/ip7z/7zip` 取 `7zip`。
3. 仓库名与应用显示名、产品名或别名匹配（忽略大小写、空格、标点）。
4. `download_url` 是 GitHub Release 资产：路径包含 `/releases/download/`，且扩展名是 `.exe` / `.msi`，或解析出的 `kind` 属于 `exe` / `msi`。

不满足则保持 `parsed`，等人工批准。

## 域名

GitHub Release 下载会重定向到：

- `github.com`
- `objects.githubusercontent.com`
- `release-assets.githubusercontent.com`

GitHub 应用的 `official_hosts` 自动包含这三个域名，否则门控会拒绝下载。

## 流程

解析任务写入 `row.result` 后调用条件判断。满足时：

- 标记 `result.auto_approved = true`
- 调用现有 `approve_request(actor="system", note="github auto-approve")`
- 复用已有应用或创建新应用，并排队 `refresh_app`

审计记录 `actor=system`，手动批准仍是 `actor=management`。

## 界面

用户提交表格的最后一列：

- `parsed` 行显示「批准」+「详情」
- 其它状态只显示「详情」
- 自动批准的记录在名称旁显示「GitHub 自动」标记

批准仍弹确认框；拒绝继续在详情里填备注。

## 测试

- 条件函数：匹配/不匹配仓库名、非 GitHub、非 Release 资产。
- 解析任务：满足条件后状态 approved、应用存在、刷新任务存在、hosts 含三个域名。
- 解析任务：名称不匹配时不自动批准。
