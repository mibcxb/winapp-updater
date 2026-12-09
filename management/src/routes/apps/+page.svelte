<script lang="ts">
  import { onMount } from "svelte";
  import { goto } from "$app/navigation";
  import { base } from "$app/paths";
  import { api } from "$lib/api";
  import type { AppListResponse } from "$lib/types";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  const PAGE_SIZE = 50;
  const statuses = ["active", "landing", "stale", "unresolved"];

  let q = $state("");
  let status = $state("");
  let pageNum = $state(1);
  let data = $state<AppListResponse | null>(null);
  let loading = $state(true);
  let error = $state("");

  const totalPages = $derived(
    data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1,
  );

  async function load() {
    loading = true;
    error = "";
    const params = new URLSearchParams({
      page: String(pageNum),
      size: String(PAGE_SIZE),
    });
    if (q.trim()) params.set("q", q.trim());
    if (status) params.set("status", status);
    try {
      data = await api<AppListResponse>(`/apps?${params.toString()}`);
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
    } finally {
      loading = false;
    }
  }

  function handleSearch(event: SubmitEvent) {
    event.preventDefault();
    pageNum = 1;
    void load();
  }

  function handleStatusChange(event: Event) {
    status = (event.currentTarget as HTMLSelectElement).value;
    pageNum = 1;
    void load();
  }

  function goToPage(next: number) {
    if (next < 1 || next > totalPages) return;
    pageNum = next;
    void load();
  }

  function appHref(key: string): string {
    return `${base}/apps/${key.split("/").map(encodeURIComponent).join("/")}`;
  }

  function openApp(key: string) {
    void goto(appHref(key));
  }

  function handleRowKeydown(event: KeyboardEvent, key: string) {
    if (event.target !== event.currentTarget) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openApp(key);
    }
  }

  function formatDate(value: string | null): string {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>收录 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>收录</h1>
    <p class="subtitle">浏览应用收录状态，点击任意行进入详情。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

<form class="filters" onsubmit={handleSearch}>
  <input
    type="search"
    placeholder="搜索 key 或显示名称"
    bind:value={q}
    aria-label="搜索应用"
  />
  <select bind:value={status} onchange={handleStatusChange} aria-label="按状态筛选">
    <option value="">全部状态</option>
    {#each statuses as value}
      <option value={value}>{value}</option>
    {/each}
  </select>
  <button type="submit" disabled={loading}>搜索</button>
</form>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}

{#if data}
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>Key</th>
          <th>显示名称</th>
          <th>状态</th>
          <th>官网</th>
          <th>最近运行</th>
          <th class="numeric">失败连续次数</th>
        </tr>
      </thead>
      <tbody>
        {#each data.items as item (item.key)}
          <tr
            role="button"
            tabindex="0"
            onclick={() => openApp(item.key)}
            onkeydown={(event) => handleRowKeydown(event, item.key)}
          >
            <td class="key" data-label="Key">{item.key}</td>
            <td data-label="显示名称">{item.display_name}</td>
            <td data-label="状态"><StatusBadge status={item.status} /></td>
            <td class="site" data-label="官网">
              {#if item.official_site}
                <a
                  href={item.official_site}
                  target="_blank"
                  rel="noreferrer"
                  onclick={(event) => event.stopPropagation()}
                >
                  {item.official_site}
                </a>
              {:else}
                <span class="muted">—</span>
              {/if}
            </td>
            <td data-label="最近运行">{formatDate(item.last_run_at)}</td>
            <td class="numeric" data-label="失败连续次数" class:bad={item.fail_streak > 0}>{item.fail_streak}</td>
          </tr>
        {:else}
          <tr>
            <td colspan="6" class="empty">没有找到应用。</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>

  <div class="pager">
    <span class="muted">共 {data.total} 条 · 第 {pageNum} / {totalPages} 页</span>
    <div class="pager-buttons">
      <button type="button" onclick={() => goToPage(pageNum - 1)} disabled={pageNum <= 1 || loading}>
        上一页
      </button>
      <button type="button" onclick={() => goToPage(pageNum + 1)} disabled={pageNum >= totalPages || loading}>
        下一页
      </button>
    </div>
  </div>
{:else if loading}
  <p class="muted">正在加载收录列表…</p>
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

  input[type="search"],
  select {
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    outline: none;
  }

  input[type="search"] {
    flex: 1;
    min-width: 220px;
  }

  input[type="search"]:focus,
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
    background: color-mix(in srgb, var(--surface-2) 82%, var(--surface));
    color: var(--muted);
    font-size: 11.5px;
    font-weight: 600;
    letter-spacing: 0.03em;
    white-space: nowrap;
  }

  td:nth-child(5),
  td.numeric {
    white-space: nowrap;
  }

  tbody tr:last-child td {
    border-bottom: none;
  }

  tbody tr {
    cursor: pointer;
    transition: background 0.12s ease;
  }

  tbody tr:hover,
  tbody tr:focus-visible {
    background: var(--accent-soft);
    outline: none;
  }

  .key {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 13px;
    white-space: nowrap;
  }

  .site a {
    word-break: break-all;
  }

  .numeric {
    text-align: right;
  }

  .bad {
    color: var(--danger);
    font-weight: 600;
  }

  .muted {
    color: var(--muted);
  }

  .empty {
    padding: 26px 14px;
    color: var(--muted);
    text-align: center;
  }

  .error {
    margin: 0 0 16px;
    padding: 10px 14px;
    border: 1px solid #f0c4c0;
    border-radius: 8px;
    background: #fdf1f0;
    color: var(--danger);
  }

  .pager {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    margin-top: 14px;
  }

  .pager-buttons {
    display: flex;
    gap: 8px;
  }

  .pager-buttons button {
    padding: 7px 14px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
  }

  .pager-buttons button:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }

  .pager-buttons button:disabled {
    opacity: 0.5;
    cursor: default;
  }

  @media (max-width: 900px) {
    .header {
      flex-direction: column;
      gap: 12px;
    }

    .filters {
      flex-direction: column;
    }

    input[type="search"],
    select {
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

    tbody tr:hover,
    tbody tr:focus-visible {
      background: var(--surface);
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

    td.key {
      white-space: normal;
      overflow-wrap: anywhere;
    }

    .site,
    .site a {
      text-align: right;
      overflow-wrap: anywhere;
    }

    .numeric {
      text-align: right;
    }

    .pager {
      flex-direction: column;
      align-items: stretch;
      gap: 10px;
    }

    .pager-buttons {
      justify-content: space-between;
    }
  }
</style>
