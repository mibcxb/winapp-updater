<script lang="ts">
  import { onMount } from "svelte";
  import { base } from "$app/paths";
  import { api } from "$lib/api";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  interface JobSummary {
    id: number;
    type: string;
    type_label: string;
    type_description: string;
    key: string;
    app_name: string | null;
    status: string;
    attempts: number;
    error: string | null;
    summary: string;
    run_after: string;
    created_at: string;
    finished_at: string | null;
    duration_ms: number | null;
  }

  interface JobList {
    items: JobSummary[];
  }

  const statuses = [
    { value: "", label: "全部状态" },
    { value: "queued", label: "排队中" },
    { value: "running", label: "运行中" },
    { value: "done", label: "已完成" },
    { value: "failed", label: "失败" },
  ];

  const jobTypes = [
    { value: "", label: "全部任务" },
    { value: "extract_release", label: "提取版本" },
    { value: "refresh_app", label: "刷新应用" },
    { value: "discover_site", label: "发现官网" },
    { value: "hash_release", label: "补算哈希" },
    { value: "parse_site_request", label: "解析用户提交" },
    { value: "analyze_site", label: "AI 分析" },
    { value: "keyword_research", label: "关键词研究" },
    { value: "expire_stale", label: "过期清理" },
    { value: "publish", label: "发布目录" },
  ];

  let status = $state("");
  let type = $state("");
  let key = $state("");
  let items = $state<JobSummary[]>([]);
  let loading = $state(true);
  let error = $state("");

  async function load() {
    loading = true;
    error = "";
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (type) params.set("type", type);
    if (key.trim()) params.set("key", key.trim());
    try {
      const data = await api<JobList>(
        `/jobs${params.size > 0 ? `?${params.toString()}` : ""}`,
      );
      items = data.items;
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
    } finally {
      loading = false;
    }
  }

  function handleSearch(event: SubmitEvent) {
    event.preventDefault();
    void load();
  }

  function jobHref(id: number): string {
    return `${base}/jobs/${id}`;
  }

  function formatDate(value: string | null): string {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function target(job: JobSummary): string {
    if (job.key === "__maintenance__") return "系统维护";
    return job.app_name ? job.app_name : job.key;
  }

  function targetSub(job: JobSummary): string {
    if (job.key === "__maintenance__") return "后台定时任务";
    return job.key;
  }

  function outcomeTone(job: JobSummary): string {
    if (job.status === "failed" || job.error) return "danger";
    if (job.status === "queued" || job.status === "running") return "muted";
    return "ok";
  }

  function shortError(value: string | null): string {
    if (!value) return "";
    const first = value.split("\n")[0];
    return first.length > 120 ? `${first.slice(0, 120)}…` : first;
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>任务 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>任务</h1>
    <p class="subtitle">每个任务在做什么、作用于哪个应用、执行结果如何。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

<form class="filters" onsubmit={handleSearch}>
  <select bind:value={status} onchange={() => void load()} aria-label="按状态筛选">
    {#each statuses as option}
      <option value={option.value}>{option.label}</option>
    {/each}
  </select>
  <select bind:value={type} onchange={() => void load()} aria-label="按任务类型筛选">
    {#each jobTypes as option}
      <option value={option.value}>{option.label}</option>
    {/each}
  </select>
  <input
    type="text"
    bind:value={key}
    placeholder="搜索应用 key，例如 mozilla/firefox"
    aria-label="按 key 筛选"
  />
  <button type="submit" disabled={loading}>筛选</button>
</form>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}

{#if loading && items.length === 0}
  <p class="muted">正在加载任务列表…</p>
{:else if items.length === 0}
  <p class="muted">没有符合条件的任务。</p>
{:else}
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>任务</th>
          <th>对象</th>
          <th>状态</th>
          <th>结果</th>
          <th>时间</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        {#each items as job (job.id)}
          <tr>
            <td class="task" data-label="任务">
              <span class="cell-body">
                <a class="task-name" href={jobHref(job.id)}>{job.type_label}</a>
                <span class="task-id">#{job.id}</span>
                <span class="task-desc">{job.type_description || job.type}</span>
              </span>
            </td>
            <td class="target" data-label="对象">
              <span class="cell-body">
                <span class="target-name">{target(job)}</span>
                <span class="target-key">{targetSub(job)}</span>
              </span>
            </td>
            <td class="status-cell" data-label="状态">
              <span class="cell-body">
                <StatusBadge status={job.status} />
                {#if job.attempts > 0}
                  <span class="attempts">尝试 {job.attempts} 次</span>
                {/if}
              </span>
            </td>
            <td class="result" data-label="结果" class:danger={outcomeTone(job) === "danger"}>
              <span class="cell-body">
                <span class="summary">{job.summary}</span>
                {#if job.error}
                  <span class="error-line" title={job.error}>{shortError(job.error)}</span>
                {/if}
              </span>
            </td>
            <td class="time" data-label="时间">
              <span class="cell-body">
                <span>{formatDate(job.finished_at ?? job.created_at)}</span>
                {#if job.duration_ms !== null && job.duration_ms !== undefined}
                  <span class="duration">耗时 {Math.round(job.duration_ms)} ms</span>
                {:else if job.status === "queued"}
                  <span class="duration">计划 {formatDate(job.run_after)}</span>
                {/if}
              </span>
            </td>
            <td class="view" data-label=""><a href={jobHref(job.id)}>查看</a></td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
{/if}

<p class="muted foot">最多显示最近 200 条任务。</p>

<style>
  .header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 24px;
  }

  h1 {
    font-size: 24px;
    letter-spacing: -0.02em;
  }

  .subtitle {
    margin: 4px 0 0;
    color: var(--muted);
  }

  .refresh {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 8px 15px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface);
    color: var(--text-soft);
    font-size: 13px;
    font-weight: 600;
    box-shadow: var(--shadow-xs);
  }

  .refresh:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }

  .refresh:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .filters {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 18px;
  }

  input,
  select {
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    outline: none;
  }

  select {
    min-width: 140px;
  }

  input {
    flex: 1;
    min-width: 220px;
  }

  input:focus,
  select:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .filters button {
    padding: 9px 18px;
    border: none;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }

  .filters button:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .table-wrap {
    overflow-x: auto;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  table {
    width: 100%;
    border-collapse: collapse;
  }

  th,
  td {
    padding: 12px 14px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: top;
  }

  th {
    background: #fafbfc;
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  tbody tr:last-child td {
    border-bottom: none;
  }

  .task-name {
    font-weight: 600;
    text-decoration: none;
  }

  .task-id {
    margin-left: 6px;
    color: var(--muted);
    font-size: 11.5px;
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
  }

  .task-desc {
    display: block;
    margin-top: 2px;
    max-width: 260px;
    color: var(--muted);
    font-size: 11.5px;
    line-height: 1.45;
  }

  .target {
    max-width: 220px;
  }

  .target-name {
    display: block;
    font-size: 13px;
    font-weight: 500;
    overflow-wrap: anywhere;
  }

  .target-key {
    display: block;
    margin-top: 2px;
    color: var(--muted);
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 11px;
    overflow-wrap: anywhere;
  }

  .status-cell {
    white-space: nowrap;
  }

  .attempts {
    display: block;
    margin-top: 3px;
    color: var(--muted);
    font-size: 11px;
  }

  .result {
    max-width: 360px;
  }

  .summary {
    display: block;
    font-size: 12.5px;
    line-height: 1.5;
    overflow-wrap: anywhere;
  }

  .result.danger .summary {
    color: var(--danger);
  }

  .error-line {
    display: block;
    margin-top: 3px;
    color: var(--danger);
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 10.5px;
    overflow-wrap: anywhere;
  }

  .time {
    white-space: nowrap;
    color: var(--muted);
    font-size: 12px;
  }

  .duration {
    display: block;
    margin-top: 2px;
    font-size: 11px;
  }

  .view {
    text-align: right;
    white-space: nowrap;
  }

  .muted {
    margin: 0;
    color: var(--muted);
  }

  .foot {
    margin-top: 12px;
    font-size: 13px;
  }

  .error {
    margin: 0 0 16px;
    padding: 10px 14px;
    border: 1px solid #f0c4c0;
    border-radius: 8px;
    background: #fdf1f0;
    color: var(--danger);
  }

  @media (max-width: 760px) {
    .header {
      flex-direction: column;
      gap: 12px;
    }

    .filters {
      flex-direction: column;
    }

    select,
    input {
      width: 100%;
      min-width: 0;
    }

    .table-wrap {
      overflow: visible;
      border: 0;
      background: transparent;
      box-shadow: none;
    }

    table,
    thead,
    tbody,
    tr,
    td {
      display: block;
    }

    thead {
      display: none;
    }

    tbody tr {
      margin-bottom: 10px;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: var(--surface);
      box-shadow: var(--shadow-sm);
      overflow: hidden;
    }

    tbody td {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 14px;
      padding: 8px 14px;
      border-bottom: 1px dashed var(--border);
      text-align: left;
    }

    tbody tr td:last-child {
      border-bottom: 0;
    }

    td::before {
      content: attr(data-label);
      flex: 0 0 auto;
      color: var(--muted);
      font-size: 11.5px;
      font-weight: 600;
    }

    td[data-label=""]::before {
      display: none;
    }

    .task,
    .target,
    .result {
      max-width: none;
    }

    .task-desc {
      max-width: none;
    }

    .cell-body {
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 3px;
      min-width: 0;
      text-align: right;
    }

    td.task .cell-body {
      align-items: flex-start;
      text-align: left;
    }

    .view {
      justify-content: flex-end;
    }

    .foot {
      text-align: center;
    }
  }
</style>
