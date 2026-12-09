<script lang="ts">
  import { onMount } from "svelte";
  import { api } from "$lib/api";

  interface PublishRun {
    catalog_version: string;
    stats: Record<string, unknown>;
    key_id: string;
    created_at: string;
  }

  interface PublishRunsResponse {
    items: PublishRun[];
  }

  let runs = $state<PublishRun[]>([]);
  let loading = $state(true);
  let error = $state("");
  let force = $state(false);
  let note = $state("");
  let publishing = $state(false);
  let publishError = $state("");
  let message = $state("");

  const currentVersion = $derived(runs[0]?.catalog_version ?? "");

  async function load() {
    loading = true;
    error = "";
    try {
      const data = await api<PublishRunsResponse>("/publish/runs");
      runs = data.items;
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
    } finally {
      loading = false;
    }
  }

  async function publish(event: SubmitEvent) {
    event.preventDefault();
    if (publishing) return;

    if (force) {
      const confirmed = confirm(
        "强制发布会忽略「无变化不发布」的限制，确定继续吗？",
      );
      if (!confirmed) return;
    }

    publishing = true;
    publishError = "";
    message = "";
    try {
      const result = await api<{ catalog_version: string }>("/publish", {
        method: "POST",
        body: JSON.stringify({ force, note: note.trim() }),
      });
      message = `发布完成，目录版本：${result.catalog_version}。`;
      note = "";
      await load();
    } catch (err) {
      publishError = err instanceof Error ? err.message : "发布失败";
    } finally {
      publishing = false;
    }
  }

  function formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function formatStats(stats: Record<string, unknown>): string {
    const entries = Object.entries(stats ?? {});
    if (entries.length === 0) return "—";
    return entries
      .map(([key, value]) => `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`)
      .join(" · ");
  }
</script>

<svelte:head>
  <title>发布 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>发布</h1>
    <p class="subtitle">查看目录发布记录，并将当前数据库内容立即发布为新版本。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}

<div class="grid">
  <section class="card current">
    <h2>当前目录版本</h2>
    {#if currentVersion}
      <p class="version">{currentVersion}</p>
      <p class="muted">
        最近发布：{formatDate(runs[0].created_at)} · 签名密钥 {runs[0].key_id}
      </p>
    {:else}
      <p class="muted">暂无发布记录。</p>
    {/if}
  </section>

  <section class="card">
    <h2>立即发布</h2>
    <form onsubmit={publish}>
      <label class="checkbox">
        <input type="checkbox" bind:checked={force} disabled={publishing} />
        强制发布（忽略无变化检查）
      </label>
      <label for="publish-note">发布说明（可选）</label>
      <textarea
        id="publish-note"
        rows="3"
        bind:value={note}
        placeholder="记录本次发布的原因或内容"
        disabled={publishing}
      ></textarea>
      <div class="actions">
        <button type="submit" disabled={publishing}>
          {publishing ? "发布中…" : "立即发布"}
        </button>
        {#if force}
          <span class="warn">强制发布会生成新版本，即使内容没有变化。</span>
        {/if}
      </div>
    </form>
    {#if publishError}
      <p class="inline-error" role="alert">{publishError}</p>
    {/if}
    {#if message}
      <p class="notice" role="status">{message}</p>
    {/if}
  </section>
</div>

<section class="card">
  <h2>发布记录</h2>
  {#if loading && runs.length === 0}
    <p class="muted">正在加载发布记录…</p>
  {:else if runs.length === 0}
    <p class="muted">暂无发布记录。</p>
  {:else}
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>目录版本</th>
            <th>签名密钥</th>
            <th>统计</th>
            <th>发布时间</th>
          </tr>
        </thead>
        <tbody>
          {#each runs as run, index (`${run.catalog_version}-${index}`)}
            <tr>
              <td class="version-cell" data-label="目录版本">{run.catalog_version}</td>
              <td data-label="签名密钥"><code>{run.key_id}</code></td>
              <td class="stats" data-label="统计">{formatStats(run.stats)}</td>
              <td data-label="发布时间">{formatDate(run.created_at)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</section>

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

  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
    gap: 16px;
    margin-bottom: 16px;
  }

  .card {
    margin-bottom: 16px;
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .grid .card {
    margin-bottom: 0;
  }

  h2 {
    margin-bottom: 12px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  .version {
    margin: 0 0 8px;
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 28px;
    font-weight: 700;
    line-height: 1.2;
  }

  .version-cell {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 13px;
    white-space: nowrap;
  }

  label {
    display: block;
    margin-bottom: 6px;
    color: var(--muted);
    font-size: 13px;
  }

  label.checkbox {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 12px;
    color: var(--text);
  }

  input[type="checkbox"] {
    width: 15px;
    height: 15px;
    accent-color: var(--accent);
  }

  textarea {
    width: 100%;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fff;
    color: var(--text);
    outline: none;
    resize: vertical;
  }

  textarea:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    margin-top: 12px;
  }

  .actions button {
    padding: 9px 20px;
    border: none;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }

  .actions button:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .warn {
    margin: 0;
    padding: 6px 10px;
    border: 1px solid #f0d9a8;
    border-radius: 8px;
    background: #fdf6e6;
    color: var(--warning);
    font-size: 12px;
  }

  .table-wrap {
    overflow-x: auto;
    border: 1px solid var(--border);
    border-radius: 8px;
  }

  table {
    width: 100%;
    border-collapse: collapse;
  }

  th,
  td {
    padding: 10px 13px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: top;
  }

  th {
    background: #fafbfc;
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
  }

  tbody tr:last-child td {
    border-bottom: none;
  }

  .stats {
    color: var(--muted);
    font-size: 12px;
    overflow-wrap: anywhere;
  }

  code {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
  }

  .muted {
    margin: 0;
    color: var(--muted);
  }

  .inline-error {
    margin: 12px 0 0;
    padding: 8px 12px;
    border: 1px solid #f0c4c0;
    border-radius: 8px;
    background: #fdf1f0;
    color: var(--danger);
    font-size: 13px;
  }

  .notice {
    margin: 12px 0 0;
    padding: 8px 12px;
    border: 1px solid #b7e1c8;
    border-radius: 8px;
    background: #eaf7ef;
    color: var(--success);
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

    .grid {
      grid-template-columns: 1fr;
      gap: 12px;
    }

    .table-wrap {
      overflow: visible;
      border: 0;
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

    .version-cell {
      white-space: normal;
      overflow-wrap: anywhere;
    }

    .actions button {
      width: 100%;
    }
  }
</style>
