# 应用卸载设计（2026-12-03）

## 目标

在应用列表每行提供“卸载”入口：
- 注册表应用调用其官方 `UninstallString`，交互式运行，不静默。
- 便携版把安装目录和指向它的桌面快捷方式移到回收站，可从回收站恢复。
- 卸载前弹确认框；卸载后自动复扫。

## 非目标

- 不实现静默卸载、批量卸载或强制结束进程。
- 不删除注册表应用的文件；只运行应用自己的卸载程序。
- 不永久删除便携版目录；不绕过回收站。
- 不允许前端传入任意路径或命令；后端只接受本地扫描实例 ID。

## 数据模型

- `LocalApp` 新增：
  - `uninstall_string: Option<String>`：注册表 `UninstallString`，去空白；便携版为 `None`。
  - `local_id: String`：本地实例稳定 ID，优先 exe 路径，其次安装目录，最后名称，统一小写。
- `UpdatableItem` 新增 `local_id: String`、`can_uninstall: bool`。
- `AppState` 新增 `apps: Mutex<Vec<LocalApp>>`；`scan_apps` 与 `check_updates` 每次扫描后写入。
- `uninstall_app` 只接收 `local_id`，从 `AppState.apps` 查找；找不到返回 `E_UNINSTALL_MISSING`。

## 注册表应用卸载

1. 取 `uninstall_string`，为空则按钮不显示。
2. 解析为“程序 + 参数”：
   - 优先处理以引号包裹的程序路径。
   - 否则在 `.exe`（大小写不敏感）后切分，兼容未加引号但含空格的路径。
   - 无 `.exe` 时按第一个空白切分。
3. 通过 PowerShell `Start-Process -FilePath <程序> -ArgumentList <参数> -Verb RunAs -Wait` 交互式运行；
   仅在参数非空时传 `-ArgumentList`。
4. 在 PowerShell 中用 `[Environment]::ExpandEnvironmentVariables()` 展开 `%VAR%`。
5. 不添加 `/S`、`/quiet`、`/qn` 等静默参数。
6. UAC 取消映射为 `E_UNINSTALL_UAC_CANCELLED`；非零退出为 `E_UNINSTALL_EXIT`；启动失败为 `E_UNINSTALL_LAUNCH`。

## 便携版卸载

1. 仅 `Source::Shortcut` 且 `install_path` 存在时显示按钮。
2. 后端安全校验，任一命中即拒绝 `E_UNINSTALL_UNSAFE`：
   - 不是绝对路径、目录不存在、不是目录；
   - 先 `canonicalize`；规范化结果与原路径不一致（含 `..`、符号链接、junction 等路径跳转）时拒绝；
   - 同一安装目录被多个便携实例共享时拒绝自动删除，列表显示“共享目录”，请手动处理；
   - 路径层级不足（盘符根、`C:\某目录` 这类过浅路径）；
   - 位于 `%SystemRoot%`、`%ProgramFiles%`、`%ProgramFiles(x86)%`、`%ProgramData%`；
   - 等于 `%USERPROFILE%`、`%LOCALAPPDATA%`、`%APPDATA%`、`%TEMP%`、桌面目录；
   - 位于 `%LOCALAPPDATA%\winapp-updater`（本应用数据）；
   - 与任一注册表应用的安装目录相同、互相包含。
3. 通过 PowerShell + `Microsoft.VisualBasic.FileIO.FileSystem` 把目录移到回收站：
   `DeleteDirectory(path, OnlyErrorDialogs, SendToRecycleBin)`。
4. 扫描 `%USERPROFILE%\Desktop` 与 `%PUBLIC%\Desktop` 的 `.lnk`，目标位于该目录内的快捷方式同样移到回收站。
5. 回收站失败时返回 `E_UNINSTALL_IO`，不回退为永久删除。
6. 不需要 UAC；权限不足时返回错误。

## UI

- 每行直接显示“卸载”：
  - 可更新行：操作区末尾的次要危险按钮。
  - 未识别行：与“搜索官网 / 提交官网”并列。
  - 已是最新、已跳过紧凑行：操作组内增加“卸载”。
- 仅当 `can_uninstall` 为真时显示。
- 确认弹窗：
  - 注册表：显示应用名、发布者、安装路径，提示“将启动官方卸载程序，可能需要管理员权限，不会静默卸载”。
  - 便携版：显示应用名和完整目录，提示“将把整个目录和指向它的桌面快捷方式移到回收站，可从回收站恢复”。
  - 按钮：取消 / 确认卸载（危险色）。
- 卸载中显示行内“卸载中…”并禁用按钮；`uninstall://result` 成功后调用 `refresh(false)` 复扫。
- 失败时弹窗或状态栏显示错误，不复扫。

## 错误码

| 码 | 触发 | 提示 |
|---|---|---|
| `E_UNINSTALL_MISSING` | 找不到扫描实例/没有卸载命令 | 请先重新扫描 |
| `E_UNINSTALL_UNSAFE` | 便携版目录命中安全拒绝规则 | 已阻止，请手动处理 |
| `E_UNINSTALL_LAUNCH` | 启动卸载程序失败 | 打开安装目录手动卸载 |
| `E_UNINSTALL_UAC_CANCELLED` | 用户取消 UAC | 应用仍在列表中 |
| `E_UNINSTALL_EXIT` | 卸载程序非零退出 | 显示退出码 |
| `E_UNINSTALL_IO` | 回收站操作失败 | 打开目录手动删除 |

## 测试

- `UninstallString` 解析：带引号、无引号含空格、MSI、`rundll32`、空值。
- 命令构造：包含 `-Verb RunAs`、`-Wait`，不包含静默参数。
- 便携版路径安全：允许普通便携目录；拒绝盘符根、Windows、Program Files、用户目录根、本应用数据、注册表安装目录及其父目录。
- 扫描：注册表条目保存 `uninstall_string` 与 `local_id`；便携版 `local_id` 来自目标路径。
- 报告：`can_uninstall` 对注册表有命令、便携版有路径时为真。
- 手工：临时便携目录 + 桌面快捷方式，执行卸载后目录和快捷方式进入回收站；注册表卸载只做命令构造与 UAC 取消验证，避免误删真实应用。

## 文档

- 更新 `docs/详细设计说明书.md`：扫描字段、UI 卸载入口、错误码、安全规则。
- 更新 `docs/验收清单.md`：注册表卸载、便携版回收站、取消 UAC、无卸载命令时不显示按钮。
