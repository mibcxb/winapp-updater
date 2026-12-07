<script lang="ts">
  import { onMount } from "svelte";
  import { base } from "$app/paths";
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

  const statusTone: Record<string, string> = {
    active: "green",
    landing: "amber",
    stale: "red",
    unresolved: "slate",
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

  function totalJobs(data: Dashboard): number {
    return Object.values(data.jobs).reduce((sum, count) => sum + count, 0);
  }

  function totalStorage(data: Dashboard): number {
    return Object.values(data.storage).reduce((sum, size) => sum + size.bytes, 0);
  }

  function share(count: number, total: number): number {
    if (!total) return 0;
    return Math.round((count / total) * 100);
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>仪表盘 · 管理台</title>
</svelte:head>

<header class="page-head">
  <div>
    <p class="eyebrow">Overview</p>
    <h1>仪表盘</h1>
    <p class="subtitle">应用状态、任务队列、发布与存储概览。</p>
  </div>
  <div class="head-actions">
    {#if dashboard}
      <span class="version-chip">配置 v{dashboard.settings_version}</span>
    {/if}
    <button class="btn-refresh" type="button" onclick={() => void load()} disabled={loading}>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
        <path d="M20 11a8 8 0 1 0-2.3 6.1" />
        <path d="M20 5v6h-6" />
      </svg>
      {loading ? "加载中…" : "刷新"}
    </button>
  </div>
</header>

{#if error}
  <p class="alert" role="alert">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7.5v5.5M12 16.5h.01" />
    </svg>
    {error}
  </p>
{/if}

{#if dashboard}
  <section class="kpi-grid" aria-label="核心指标">
    <article class="kpi kpi-blue">
      <div class="kpi-top">
        <span class="kpi-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <path d="M4 7.5 12 3l8 4.5v9L12 21l-8-4.5v-9Z" />
            <path d="M4 7.5 12 12l8-4.5" />
            <path d="M12 12v9" />
          </svg>
        </span>
        <span class="kpi-label">收录应用</span>
      </div>
      <p class="kpi-value">{dashboard.apps_total}</p>
      <p class="kpi-foot">
        {dashboard.by_status.active ?? 0} 个活跃 ·
        {dashboard.by_status.stale ?? 0} 个过期
      </p>
    </article>

    <article class="kpi kpi-amber">
      <div class="kpi-top">
        <span class="kpi-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <circle cx="12" cy="12" r="9" />
            <path d="M12 7v5l3.2 2" />
          </svg>
        </span>
        <span class="kpi-label">任务队列</span>
      </div>
      <p class="kpi-value">{totalJobs(dashboard)}</p>
      <p class="kpi-foot">
        {dashboard.jobs.running ?? 0} 个运行中 ·
        {dashboard.jobs.failed ?? 0} 个失败
      </p>
    </article>

    <article class="kpi kpi-green">
      <div class="kpi-top">
        <span class="kpi-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <path d="M13.5 4.5c3.5 0 6 2.5 6 6 0 4.5-4.5 7-9.5 8.5L5 21l2-5C8.5 11 9.9 4.5 13.5 4.5Z" />
            <circle cx="14.5" cy="9.5" r="1.8" />
          </svg>
        </span>
        <span class="kpi-label">最近发布</span>
      </div>
      <p class="kpi-value version-value">{dashboard.last_publish?.version ?? "—"}</p>
      <p class="kpi-foot">
        {dashboard.last_publish ? formatDate(dashboard.last_publish.created_at) : "暂无发布记录"}
      </p>
    </article>

    <article class="kpi kpi-violet">
      <div class="kpi-top">
        <span class="kpi-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <path d="M7 4h10a2 2 0 0 1 2 2v14l-7-3-7 3V6a2 2 0 0 1 2-2Z" />
            <path d="M9 8h6M9 12h4" />
          </svg>
        </span>
        <span class="kpi-label">存储占用</span>
      </div>
      <p class="kpi-value">{formatBytes(totalStorage(dashboard))}</p>
      <p class="kpi-foot">
        {Object.values(dashboard.storage).reduce((sum, size) => sum + size.files, 0)} 个文件
      </p>
    </article>
  </section>

  <div class="panel-grid">
    <section class="panel">
      <header class="panel-head">
        <div>
          <h2>应用状态</h2>
          <p>目录中应用的当前收录状态分布。</p>
        </div>
        <a class="panel-link" href={`${base}/apps`}>查看全部 →</a>
      </header>
      <ul class="status-list">
        {#each Object.entries(dashboard.by_status) as [status, count]}
          <li>
            <span class="status-name">
              <span class="status-dot" class:green={statusTone[status] === "green"} class:amber={statusTone[status] === "amber"} class:red={statusTone[status] === "red"}></span>
              {statusLabels[status] ?? status}
            </span>
            <span class="status-track" aria-hidden="true">
              <span
                class="status-fill"
                class:green={statusTone[status] === "green"}
                class:amber={statusTone[status] === "amber"}
                class:red={statusTone[status] === "red"}
                style={`width: ${share(count, dashboard.apps_total)}%`}
              ></span>
            </span>
            <span class="status-count">{count}</span>
            <span class="status-share">{share(count, dashboard.apps_total)}%</span>
          </li>
        {:else}
          <li class="empty-row">暂无收录应用。</li>
        {/each}
      </ul>
    </section>

    <section class="panel">
      <header class="panel-head">
        <div>
          <h2>任务队列</h2>
          <p>刷新、分析与审核任务的实时状态。</p>
        </div>
        <a class="panel-link" href={`${base}/jobs`}>任务中心 →</a>
      </header>
      <ul class="job-list">
        {#each Object.entries(dashboard.jobs) as [status, count]}
          <li>
            <span class="job-pill" class:running={status === "running"} class:failed={status === "failed"} class:queued={status === "queued"}>
              {jobLabels[status] ?? status}
            </span>
            <span class="job-count">{count}</span>
          </li>
        {:else}
          <li class="empty-row">队列为空。</li>
        {/each}
      </ul>
      <div class="quick-links">
        <a href={`${base}/keyword-research`}>关键词待审</a>
        <a href={`${base}/site-requests`}>用户提交</a>
        <a href={`${base}/publish`}>发布目录</a>
      </div>
    </section>

    <section class="panel">
      <header class="panel-head">
        <div>
          <h2>最近发布</h2>
          <p>最近一次目录发布的版本与统计。</p>
        </div>
        <a class="panel-link" href={`${base}/publish`}>发布记录 →</a>
      </header>
      {#if dashboard.last_publish}
        <div class="publish-hero">
          <span class="publish-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
              <path d="M13.5 4.5c3.5 0 6 2.5 6 6 0 4.5-4.5 7-9.5 8.5L5 21l2-5C8.5 11 9.9 4.5 13.5 4.5Z" />
              <circle cx="14.5" cy="9.5" r="1.8" />
            </svg>
          </span>
          <div>
            <p class="publish-version">{dashboard.last_publish.version}</p>
            <p class="muted">{formatDate(dashboard.last_publish.created_at)}</p>
          </div>
        </div>
        <ul class="stat-list">
          {#each Object.entries(dashboard.last_publish.stats) as [key, value]}
            <li>
              <span class="stat-key">{key}</span>
              <span class="stat-value">{formatStatValue(value)}</span>
            </li>
          {/each}
        </ul>
      {:else}
        <p class="muted empty-block">暂无发布记录。</p>
      {/if}
    </section>

    <section class="panel">
      <header class="panel-head">
        <div>
          <h2>存储占用</h2>
          <p>发布版本、当前目录与证据文件占用。</p>
        </div>
        <a class="panel-link" href={`${base}/maintenance`}>维护 →</a>
      </header>
      <ul class="storage-list">
        {#each Object.entries(dashboard.storage) as [key, size]}
          <li>
            <div class="storage-main">
              <span class="storage-name">{storageLabels[key] ?? key}</span>
              <span class="storage-size">{formatBytes(size.bytes)}</span>
            </div>
            <div class="storage-track" aria-hidden="true">
              <span
                class="storage-fill"
                style={`width: ${share(size.bytes, totalStorage(dashboard) || 1)}%`}
              ></span>
            </div>
            <span class="storage-files">{size.files} 个文件</span>
          </li>
        {:else}
          <li class="empty-row">暂无存储数据。</li>
        {/each}
      </ul>
    </section>
  </div>
{:else if loading}
  <div class="loading-grid" aria-live="polite">
    <span class="skeleton"></span>
    <span class="skeleton"></span>
    <span class="skeleton"></span>
    <span class="skeleton"></span>
  </div>
  <p class="muted loading-text">正在加载仪表盘…</p>
{/if}

<style>
  .page-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 24px;
  }

  .eyebrow {
    margin: 0 0 6px;
    color: var(--accent);
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.16em;
    text-transform: uppercase;
  }

  h1 {
    font-size: 26px;
    line-height: 1.2;
    letter-spacing: -0.02em;
  }

  .subtitle {
    margin: 6px 0 0;
    color: var(--muted);
  }

  .head-actions {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .version-chip {
    padding: 6px 11px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface);
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
    box-shadow: var(--shadow-xs);
  }

  .btn-refresh {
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

  .btn-refresh svg {
    width: 15px;
    height: 15px;
  }

  .btn-refresh:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
    box-shadow: var(--focus-ring);
  }

  .btn-refresh:disabled {
    opacity: 0.6;
  }

  .alert {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    margin: 0 0 18px;
    padding: 11px 14px;
    border: 1px solid #f0c4c0;
    border-radius: 12px;
    background: var(--danger-soft);
    color: var(--danger);
    font-size: 13px;
  }

  .alert svg {
    width: 17px;
    height: 17px;
    flex: 0 0 auto;
    margin-top: 2px;
  }

  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 14px;
    margin-bottom: 24px;
  }

  .kpi {
    position: relative;
    overflow: hidden;
    padding: 18px 18px 16px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .kpi::after {
    content: "";
    position: absolute;
    top: -46px;
    right: -40px;
    width: 130px;
    height: 130px;
    border-radius: 50%;
    background: var(--kpi-glow, transparent);
    pointer-events: none;
  }

  .kpi-blue {
    --kpi-color: #2563eb;
    --kpi-bg: #e8efff;
    --kpi-glow: radial-gradient(circle, rgba(37, 99, 235, 0.14), transparent 68%);
  }

  .kpi-amber {
    --kpi-color: #b45309;
    --kpi-bg: #fdf1d8;
    --kpi-glow: radial-gradient(circle, rgba(245, 158, 11, 0.16), transparent 68%);
  }

  .kpi-green {
    --kpi-color: #0f7a52;
    --kpi-bg: #e3f6ec;
    --kpi-glow: radial-gradient(circle, rgba(16, 185, 129, 0.15), transparent 68%);
  }

  .kpi-violet {
    --kpi-color: #6d28d9;
    --kpi-bg: #f0e9fe;
    --kpi-glow: radial-gradient(circle, rgba(124, 58, 237, 0.14), transparent 68%);
  }

  .kpi-top {
    display: flex;
    align-items: center;
    gap: 9px;
  }

  .kpi-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    height: 32px;
    border-radius: 10px;
    background: var(--kpi-bg);
    color: var(--kpi-color);
  }

  .kpi-icon svg {
    width: 18px;
    height: 18px;
  }

  .kpi-label {
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
  }

  .kpi-value {
    margin: 14px 0 0;
    font-size: 30px;
    font-weight: 700;
    line-height: 1.1;
    letter-spacing: -0.03em;
  }

  .kpi-value.version-value {
    overflow: hidden;
    font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace;
    font-size: 21px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .kpi-foot {
    margin: 7px 0 0;
    color: var(--muted);
    font-size: 11.5px;
  }

  .panel-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
  }

  .panel {
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .panel-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 16px;
  }

  .panel-head h2 {
    font-size: 15px;
    font-weight: 650;
  }

  .panel-head p {
    margin: 3px 0 0;
    color: var(--muted);
    font-size: 12px;
  }

  .panel-link {
    flex: 0 0 auto;
    color: var(--accent);
    font-size: 12px;
    font-weight: 600;
    text-decoration: none;
  }

  .panel-link:hover {
    text-decoration: underline;
  }

  .status-list {
    display: flex;
    flex-direction: column;
    gap: 13px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .status-list li {
    display: grid;
    grid-template-columns: 92px minmax(0, 1fr) 34px 42px;
    align-items: center;
    gap: 10px;
    font-size: 12.5px;
  }

  .status-name {
    display: flex;
    align-items: center;
    gap: 7px;
    color: var(--text-soft);
  }

  .status-dot {
    width: 7px;
    height: 7px;
    flex: 0 0 auto;
    border-radius: 50%;
    background: var(--muted);
  }

  .status-dot.green,
  .status-fill.green {
    background: #10b981;
  }

  .status-dot.amber,
  .status-fill.amber {
    background: #f59e0b;
  }

  .status-dot.red,
  .status-fill.red {
    background: #ef4444;
  }

  .status-track {
    height: 7px;
    overflow: hidden;
    border-radius: 999px;
    background: var(--surface-3);
  }

  .status-fill {
    display: block;
    height: 100%;
    border-radius: 999px;
    background: var(--muted);
    transition: width 0.35s ease;
  }

  .status-count {
    font-weight: 650;
    text-align: right;
  }

  .status-share {
    color: var(--muted);
    font-size: 11.5px;
    text-align: right;
  }

  .job-list {
    display: flex;
    flex-direction: column;
    gap: 9px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .job-list li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 9px 11px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface-2);
  }

  .job-pill {
    display: inline-flex;
    align-items: center;
    padding: 2px 9px;
    border-radius: 999px;
    background: var(--surface-3);
    color: var(--muted);
    font-size: 11.5px;
    font-weight: 600;
  }

  .job-pill.running {
    background: var(--accent-soft);
    color: var(--accent);
  }

  .job-pill.failed {
    background: var(--danger-soft);
    color: var(--danger);
  }

  .job-pill.queued {
    background: var(--warning-soft);
    color: var(--warning);
  }

  .job-count {
    font-size: 16px;
    font-weight: 650;
  }

  .quick-links {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 16px;
    padding-top: 14px;
    border-top: 1px solid var(--border);
  }

  .quick-links a {
    padding: 6px 10px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text-soft);
    font-size: 12px;
    font-weight: 500;
    text-decoration: none;
  }

  .quick-links a:hover {
    border-color: var(--accent);
    background: var(--accent-soft);
    color: var(--accent);
  }

  .publish-hero {
    display: flex;
    align-items: center;
    gap: 13px;
    padding: 14px;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: linear-gradient(135deg, var(--surface-2), var(--surface));
  }

  .publish-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    flex: 0 0 auto;
    border-radius: 12px;
    background: var(--success-soft);
    color: var(--success);
  }

  .publish-icon svg {
    width: 21px;
    height: 21px;
  }

  .publish-version {
    margin: 0;
    font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace;
    font-size: 16px;
    font-weight: 650;
    word-break: break-all;
  }

  .stat-list {
    display: flex;
    flex-direction: column;
    gap: 0;
    margin: 14px 0 0;
    padding: 0;
    list-style: none;
  }

  .stat-list li {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    padding: 7px 2px;
    border-bottom: 1px dashed var(--border);
    font-size: 12.5px;
  }

  .stat-list li:last-child {
    border-bottom: 0;
  }

  .stat-key {
    color: var(--muted);
  }

  .stat-value {
    font-weight: 600;
    text-align: right;
  }

  .storage-list {
    display: flex;
    flex-direction: column;
    gap: 14px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .storage-list li {
    display: grid;
    gap: 5px;
  }

  .storage-main {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 10px;
  }

  .storage-name {
    color: var(--text-soft);
    font-size: 12.5px;
    font-weight: 500;
  }

  .storage-size {
    font-size: 12.5px;
    font-weight: 650;
  }

  .storage-track {
    height: 7px;
    overflow: hidden;
    border-radius: 999px;
    background: var(--surface-3);
  }

  .storage-fill {
    display: block;
    height: 100%;
    border-radius: 999px;
    background: linear-gradient(90deg, #60a5fa, #2563eb);
    transition: width 0.35s ease;
  }

  .storage-files {
    color: var(--muted);
    font-size: 11px;
  }

  .muted {
    margin: 0;
    color: var(--muted);
  }

  .empty-row,
  .empty-block {
    color: var(--muted);
    font-size: 12.5px;
  }

  .empty-block {
    padding: 18px 0;
  }

  .loading-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 14px;
  }

  .skeleton {
    height: 132px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: linear-gradient(100deg, var(--surface) 30%, var(--surface-2) 50%, var(--surface) 70%);
    background-size: 220% 100%;
    animation: shimmer 1.3s ease-in-out infinite;
  }

  @keyframes shimmer {
    from {
      background-position: 160% 0;
    }
    to {
      background-position: -60% 0;
    }
  }

  .loading-text {
    margin-top: 14px;
    font-size: 12.5px;
  }

  @media (max-width: 1080px) {
    .kpi-grid {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .panel-grid {
      grid-template-columns: 1fr;
    }
  }

  @media (max-width: 620px) {
    .page-head {
      flex-direction: column;
    }

    .head-actions {
      width: 100%;
      justify-content: space-between;
    }

    .kpi-grid {
      grid-template-columns: 1fr;
    }

    .loading-grid {
      grid-template-columns: 1fr 1fr;
    }

    .status-list li {
      grid-template-columns: 78px minmax(0, 1fr) 28px 38px;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .skeleton {
      animation: none;
    }
  }
</style>
