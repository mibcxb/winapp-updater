# 应用列表排序设计（2026-12-03）

## 目标

四个分组（可更新、已是最新、未识别、已跳过）统一按应用名升序排列，解决当前按注册表枚举顺序导致的杂乱。

## 规则

- 使用 `pinyin-pro` 的 `pinyin(name, { toneType: "none", nonZh: "consecutive" })` 生成排序键，再用 `Intl.Collator("en", { numeric: true, sensitivity: "base" })` 比较：中文按拼音与英文交错排列，数字自然序，大小写不敏感。直接用 `zh-CN` 排序会把中文整体排在英文之前，不符合按名称升序的预期。
- 同名时按安装路径升序，保证多个便携副本相邻且顺序稳定。
- 未识别分组使用 `local.name`，其余分组使用 `display_name`。
- 排序只影响展示，不改变目录 key、实例 ID、下载或安装逻辑。

## 实现位置

- `client/src/routes/+page.svelte`：`check_updates` 返回后统一排序四个数组。
- 不修改服务端或 Rust 扫描顺序。

## 验证

- `npm run check`、`npm run build` 通过。
- 手工确认四个分组均按名称排列；两个同名便携副本按路径相邻。
