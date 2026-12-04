<script lang="ts">
  import { onMount } from "svelte";
  import { api } from "$lib/api";
  import type { Dashboard } from "$lib/types";

  const statusLabels: Record<string, string> = {
    active: "活跃",
    landing: "落地页",
    stale: "过期",
    unresolved: "未解析",
  };

  const jobLabels: Record<string, string> = {
    queued: "排队",
    running: "运行中",
    failed: "失败",
  };

  const storageLabels: Record<string, string> = {
    releases: "发布版本",
    current: "当前版本",
    evidence: "证据文件",
  };

  let dashboard = $state<Dashboard | null>(null);
  let loading = $state(true);
  let error = $state("");

  async function load() {
    loading = true;
    error = "";
    try {
      dashboard = await api<Dashboard>("/dashboard");
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
    } finally {
      loading = false;
    }
  }

  function formatBytes(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let value = bytes / 1024;
    let index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value /= 1024;
      index += 1;
    }
    return `${value.toFixed(value >= 10 ? 1 : 2)} ${units[index]}`;
  }

  function formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function formatStatValue(value: unknown): string {
    return typeof value === "string" ? value : (JSON.stringify(value) ?? String(value));
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>仪表盘 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>仪表盘</h1>
    <p class="subtitle">应用状态、任务队列、发布与存储概览。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}

{#if dashboard}
  <div class="grid">
    <section class="card">
      <h2>应用总数</h2>
      <p class="metric">{dashboard.apps_total}</p>
      <ul class="status-list">
        {#each Object.entries(dashboard.by_status) as [status, count]}
          <li>
            <span class="dot" class:active={status === "active"}></span>
            <span class="status-name">{statusLabels[status] ?? status}</span>
            <span class="status-count">{count}</span>
          </li>
        {/each}
      </ul>
    </section>

    <section class="card">
      <h2>任务队列</h2>
      <ul class="status-list jobs">
        {#each Object.entries(dashboard.jobs) as [status, count]}
          <li>
            <span class="status-name">{jobLabels[status] ?? status}</span>
            <span class="status-count">{count}</span>
          </li>
        {/each}
      </ul>
    </section>

    <section class="card">
      <h2>最近发布</h2>
      {#if dashboard.last_publish}
        <p class="publish-version">{dashboard.last_publish.version}</p>
        <p class="muted">{formatDate(dashboard.last_publish.created_at)}</p>
        <ul class="status-list stats">
          {#each Object.entries(dashboard.last_publish.stats) as [key, value]}
            <li>
              <span class="status-name">{key}</span>
              <span class="status-count">{formatStatValue(value)}</span>
            </li>
          {/each}
        </ul>
      {:else}
        <p class="muted">暂无发布记录。</p>
      {/if}
    </section>

    <section class="card">
      <h2>存储占用</h2>
      <ul class="status-list storage">
        {#each Object.entries(dashboard.storage) as [key, size]}
          <li>
            <span class="status-name">{storageLabels[key] ?? key}</span>
            <span class="status-count">
              {formatBytes(size.bytes)}
              <span class="files">· {size.files} 个文件</span>
            </span>
          </li>
        {/each}
      </ul>
    </section>

    <section class="card">
      <h2>设置版本</h2>
      <p class="metric">v{dashboard.settings_version}</p>
      <p class="muted">运行时配置当前版本号。</p>
    </section>
  </div>
{:else if loading}
  <p class="muted">正在加载仪表盘…</p>
{/if}

<style>
  .header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 20px;
  }

  h1 {
    font-size: 22px;
  }

  .subtitle {
    margin: 4px 0 0;
    color: var(--muted);
  }

  .refresh {
    padding: 8px 16px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
  }

  .refresh:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }

  .refresh:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
    gap: 16px;
  }

  .card {
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: 0 1px 2px rgba(23, 32, 43, 0.04);
  }

  h2 {
    margin-bottom: 12px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  .metric {
    margin: 0 0 12px;
    font-size: 32px;
    font-weight: 700;
    line-height: 1.1;
  }

  .status-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .status-list li {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .status-list.jobs li,
  .status-list.storage li,
  .status-list.stats li {
    justify-content: space-between;
  }

  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--muted);
  }

  .dot.active {
    background: var(--success);
  }

  .status-name {
    color: var(--muted);
  }

  .status-count {
    margin-left: auto;
    font-weight: 600;
  }

  .status-list.jobs li .status-count,
  .status-list.storage li .status-count,
  .status-list.stats li .status-count {
    margin-left: 0;
  }

  .files {
    color: var(--muted);
    font-weight: 400;
  }

  .publish-version {
    margin: 0;
    font-family: "Cascadia Code", Consolas, monospace;
    font-size: 18px;
    font-weight: 600;
    word-break: break-all;
  }

  .publish-version + .muted {
    margin-top: 4px;
    margin-bottom: 12px;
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
</style>
