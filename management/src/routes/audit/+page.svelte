<script lang="ts">
  import { onMount } from "svelte";
  import { api } from "$lib/api";

  interface AuditEntry {
    id: number;
    actor: string;
    action: string;
    key: string | null;
    detail: Record<string, unknown>;
    created_at: string;
  }

  interface AuditList {
    items: AuditEntry[];
  }

  const actionSuggestions = [
    "analysis.adopt",
    "analysis.create",
    "analysis.reject",
    "app.batch",
    "app.hash",
    "app.refresh",
    "maintenance.prune_releases",
    "maintenance.purge_audit",
    "maintenance.purge_evidence",
    "maintenance.purge_jobs",
    "override.delete",
    "override.put",
    "publish",
    "settings.update",
    "site_request.approve",
    "site_request.reject",
  ];

  let action = $state("");
  let key = $state("");
  let items = $state<AuditEntry[]>([]);
  let loading = $state(true);
  let error = $state("");

  async function load() {
    loading = true;
    error = "";
    const params = new URLSearchParams({ limit: "200" });
    if (action.trim()) params.set("action", action.trim());
    if (key.trim()) params.set("key", key.trim());
    try {
      const data = await api<AuditList>(`/audit?${params.toString()}`);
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

  function reset() {
    action = "";
    key = "";
    void load();
  }

  function formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function formatDetail(detail: Record<string, unknown>): string {
    if (!detail || Object.keys(detail).length === 0) return "—";
    return JSON.stringify(detail, null, 2);
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>审计 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>审计</h1>
    <p class="subtitle">查看管理操作记录，可按动作和 key 筛选，最多返回最近 200 条。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

<form class="filters" onsubmit={handleSearch}>
  <input
    type="text"
    bind:value={action}
    list="audit-actions"
    placeholder="动作，例如 publish"
    aria-label="按动作筛选"
  />
  <datalist id="audit-actions">
    {#each actionSuggestions as value}
      <option value={value}></option>
    {/each}
  </datalist>
  <input
    type="text"
    bind:value={key}
    placeholder="key，例如 demo/app"
    aria-label="按 key 筛选"
  />
  <button type="submit" disabled={loading}>筛选</button>
  <button class="secondary" type="button" onclick={reset} disabled={loading}>
    重置
  </button>
</form>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}

{#if loading && items.length === 0}
  <p class="muted">正在加载审计记录…</p>
{:else if items.length === 0}
  <p class="muted">没有符合条件的审计记录。</p>
{:else}
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th class="numeric">ID</th>
          <th>时间</th>
          <th>操作者</th>
          <th>动作</th>
          <th>Key</th>
          <th>详情</th>
        </tr>
      </thead>
      <tbody>
        {#each items as entry (entry.id)}
          <tr>
            <td class="numeric" data-label="ID">{entry.id}</td>
            <td class="time" data-label="时间">{formatDate(entry.created_at)}</td>
            <td data-label="操作者">{entry.actor}</td>
            <td data-label="动作"><code>{entry.action}</code></td>
            <td class="key" data-label="Key">{entry.key ?? "—"}</td>
            <td class="detail-cell" data-label="详情">
              <pre class="detail">{formatDetail(entry.detail)}</pre>
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
{/if}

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

  input {
    flex: 1;
    min-width: 210px;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    outline: none;
  }

  input:focus {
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

  .filters button.secondary {
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
  }

  .filters button.secondary:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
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

  .numeric {
    text-align: right;
  }

  .time {
    white-space: nowrap;
    color: var(--muted);
  }

  code {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
  }

  .key {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
    overflow-wrap: anywhere;
  }

  .detail-cell {
    min-width: 260px;
    max-width: 460px;
  }

  .detail {
    max-height: 220px;
    margin: 0;
    padding: 8px 10px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: #fbfcfd;
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 11px;
    line-height: 1.45;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  .muted {
    margin: 0;
    color: var(--muted);
  }

  .error {
    margin: 0 0 16px;
    padding: 10px 14px;
    border: 1px solid #f0c4c0;
    border-radius: 8px;
    background: #fdf1f0;
    color: var(--danger);
  }

  @media (max-width: 900px) {
    .header {
      flex-direction: column;
      gap: 12px;
    }

    .filters {
      flex-direction: column;
    }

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
      white-space: normal;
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

    .detail-cell {
      display: block;
      min-width: 0;
      max-width: none;
    }

    .detail-cell::before {
      display: block;
      margin-bottom: 5px;
    }

    .detail {
      max-height: 180px;
    }
  }
</style>
