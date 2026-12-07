<script lang="ts">
  import { onMount } from "svelte";
  import { base } from "$app/paths";
  import { api } from "$lib/api";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  interface JobSummary {
    id: number;
    type: string;
    key: string;
    status: string;
    error: string | null;
    attempts: number;
  }

  interface JobList {
    items: JobSummary[];
  }

  const statuses = ["queued", "running", "done", "failed"];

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
    if (type.trim()) params.set("type", type.trim());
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

  function handleStatusChange(event: Event) {
    status = (event.currentTarget as HTMLSelectElement).value;
    void load();
  }

  function jobHref(id: number): string {
    return `${base}/jobs/${id}`;
  }

  function shortError(value: string | null): string {
    if (!value) return "—";
    return value.length > 120 ? `${value.slice(0, 120)}…` : value;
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
    <p class="subtitle">查看后台任务队列、失败原因和证据文件。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

<form class="filters" onsubmit={handleSearch}>
  <select bind:value={status} onchange={handleStatusChange} aria-label="按状态筛选">
    <option value="">全部状态</option>
    {#each statuses as value}
      <option value={value}>{value}</option>
    {/each}
  </select>
  <input
    type="text"
    bind:value={type}
    placeholder="任务类型，例如 refresh_app"
    aria-label="按任务类型筛选"
  />
  <input
    type="text"
    bind:value={key}
    placeholder="key，例如 demo/app"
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
          <th class="numeric">ID</th>
          <th>类型</th>
          <th>Key</th>
          <th>状态</th>
          <th class="numeric">尝试次数</th>
          <th>错误</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        {#each items as job (job.id)}
          <tr>
            <td class="numeric mono">
              <a href={jobHref(job.id)}>{job.id}</a>
            </td>
            <td class="mono">{job.type}</td>
            <td class="key">{job.key}</td>
            <td><StatusBadge status={job.status} /></td>
            <td class="numeric">{job.attempts}</td>
            <td class="error-cell" title={job.error ?? ""}>{shortError(job.error)}</td>
            <td class="view"><a href={jobHref(job.id)}>查看</a></td>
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

  input {
    flex: 1;
    min-width: 190px;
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
    padding: 11px 14px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: middle;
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

  .numeric {
    text-align: right;
  }

  .mono,
  .key {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 13px;
  }

  .key {
    overflow-wrap: anywhere;
  }

  .error-cell {
    max-width: 320px;
    color: var(--danger);
    overflow-wrap: anywhere;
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
</style>
