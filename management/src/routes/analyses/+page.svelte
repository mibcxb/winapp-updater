<script lang="ts">
  import { onMount } from "svelte";
  import { goto } from "$app/navigation";
  import { base } from "$app/paths";
  import { page } from "$app/state";
  import { api } from "$lib/api";
  import type { Analysis, AnalysisListResponse } from "$lib/types";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  const statuses = ["queued", "parsed", "saved", "adopted", "rejected", "failed"];

  let status = $state("");
  let items = $state<Analysis[]>([]);
  let loading = $state(true);
  let error = $state("");

  let targetType = $state<"app" | "url">("app");
  let appKey = $state(page.url.searchParams.get("app") ?? "");
  let url = $state("");
  let creating = $state(false);
  let createError = $state("");

  async function load() {
    loading = true;
    error = "";
    const params = new URLSearchParams({ limit: "100" });
    if (status) params.set("status", status);
    try {
      const data = await api<AnalysisListResponse>(`/analyses?${params.toString()}`);
      items = data.items;
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
    } finally {
      loading = false;
    }
  }

  function handleStatusChange(event: Event) {
    status = (event.currentTarget as HTMLSelectElement).value;
    void load();
  }

  async function handleCreate(event: SubmitEvent) {
    event.preventDefault();
    if (creating) return;
    createError = "";

    let body: { target_type: "app" | "url"; app_key?: string; url?: string };
    if (targetType === "app") {
      if (!appKey.trim()) {
        createError = "请填写应用 key。";
        return;
      }
      body = { target_type: "app", app_key: appKey.trim() };
    } else {
      if (!url.trim()) {
        createError = "请填写要分析的 URL。";
        return;
      }
      body = { target_type: "url", url: url.trim() };
    }

    creating = true;
    try {
      const created = await api<{ id: string; status: string }>("/analyses", {
        method: "POST",
        body: JSON.stringify(body),
      });
      await goto(`${base}/analyses/${created.id}`);
    } catch (err) {
      createError = err instanceof Error ? err.message : "创建分析失败";
    } finally {
      creating = false;
    }
  }

  function targetOf(item: Analysis): string {
    if (item.target_type === "app") return item.app_key ?? "(未知应用)";
    return item.url ?? "(未知 URL)";
  }

  function formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>AI 分析 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>AI 分析</h1>
    <p class="subtitle">对应用官网或任意 URL 发起解析，预览结果后决定是否采纳。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

<section class="card create-card">
  <h2>新建分析</h2>
  <form class="create-form" onsubmit={handleCreate}>
    <div class="row">
      <label for="target-type">目标类型</label>
      <select id="target-type" bind:value={targetType}>
        <option value="app">应用</option>
        <option value="url">URL</option>
      </select>
    </div>

    {#if targetType === "app"}
      <div class="row grow">
        <label for="app-key">应用 key</label>
        <input
          id="app-key"
          type="text"
          bind:value={appKey}
          placeholder="例如 demo/app"
          disabled={creating}
        />
      </div>
    {:else}
      <div class="row grow">
        <label for="target-url">URL</label>
        <input
          id="target-url"
          type="url"
          bind:value={url}
          placeholder="https://example.com/download"
          disabled={creating}
        />
      </div>
    {/if}

    <button type="submit" disabled={creating}>
      {creating ? "创建中…" : "发起分析"}
    </button>
  </form>
  {#if createError}
    <p class="error" role="alert">{createError}</p>
  {/if}
</section>

<div class="list-head">
  <h2>分析记录</h2>
  <select bind:value={status} onchange={handleStatusChange} aria-label="按状态筛选">
    <option value="">全部状态</option>
    {#each statuses as value}
      <option value={value}>{value}</option>
    {/each}
  </select>
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}

{#if loading && items.length === 0}
  <p class="muted">正在加载分析记录…</p>
{:else if items.length === 0}
  <p class="muted">暂无分析记录。</p>
{:else}
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>目标</th>
          <th>类型</th>
          <th>状态</th>
          <th>采纳方式</th>
          <th>创建时间</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        {#each items as item (item.id)}
          <tr>
            <td class="target" data-label="目标">
              <a href={`${base}/analyses/${item.id}`}>{targetOf(item)}</a>
            </td>
            <td data-label="类型">{item.target_type}</td>
            <td data-label="状态"><StatusBadge status={item.status} /></td>
            <td data-label="采纳方式">{item.adopted_mode ?? "—"}</td>
            <td data-label="创建时间">{formatDate(item.created_at)}</td>
            <td class="view" data-label="">
              <a href={`${base}/analyses/${item.id}`}>查看</a>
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

  .card {
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .create-card {
    margin-bottom: 22px;
  }

  h2 {
    margin-bottom: 12px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  .create-form {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 12px;
  }

  .row {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .row.grow {
    flex: 1;
    min-width: 220px;
  }

  label {
    color: var(--muted);
    font-size: 13px;
  }

  input,
  select {
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    outline: none;
  }

  input:focus,
  select:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .create-form button {
    padding: 9px 18px;
    border: none;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }

  .create-form button:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .list-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 12px;
  }

  .list-head h2 {
    margin-bottom: 0;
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

  .target {
    max-width: 420px;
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

    .list-head {
      flex-direction: column;
      align-items: stretch;
      gap: 8px;
    }

    .list-head select {
      width: 100%;
    }

    .create-form {
      flex-direction: column;
      align-items: stretch;
    }

    .create-form .row,
    .row.grow {
      width: 100%;
      min-width: 0;
    }

    .create-form button {
      width: 100%;
    }

    input,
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

    .target {
      max-width: none;
    }

    .view {
      justify-content: flex-end;
    }
  }
</style>
