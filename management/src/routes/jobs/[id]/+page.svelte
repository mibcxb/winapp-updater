<script lang="ts">
  import { base } from "$app/paths";
  import { page } from "$app/state";
  import { api } from "$lib/api";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  interface JobDetail {
    id: number;
    type: string;
    key: string;
    status: string;
    attempts: number;
    error: string | null;
    run_after: string;
    locked_by: string | null;
    created_at: string;
  }

  interface EvidenceItem {
    id: number;
    kind: string;
    url: string;
    sha256: string;
  }

  interface EvidenceList {
    items: EvidenceItem[];
  }

  let job = $state<JobDetail | null>(null);
  let evidence = $state<EvidenceItem[]>([]);
  let loading = $state(true);
  let error = $state("");
  let evidenceError = $state("");

  $effect(() => {
    const id = page.params.id;
    if (id) void load(id);
  });

  async function load(id: string) {
    loading = true;
    error = "";
    evidenceError = "";
    evidence = [];
    try {
      job = await api<JobDetail>(`/jobs/${encodeURIComponent(id)}`);
    } catch (err) {
      job = null;
      error = err instanceof Error ? err.message : "加载失败";
      loading = false;
      return;
    }

    try {
      const data = await api<EvidenceList>(
        `/jobs/${encodeURIComponent(id)}/evidence`,
      );
      evidence = data.items;
    } catch (err) {
      evidenceError = err instanceof Error ? err.message : "证据加载失败";
    } finally {
      loading = false;
    }
  }

  function refresh() {
    if (job) void load(String(job.id));
  }

  function evidenceHref(item: EvidenceItem): string {
    return `${base}/api/evidence/${item.id}`;
  }

  function isImage(item: EvidenceItem): boolean {
    return item.kind === "screenshot";
  }

  function formatDate(value: string | null): string {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function display(value: string | null): string {
    return value && value.length > 0 ? value : "—";
  }
</script>

<svelte:head>
  <title>{job ? `任务 #${job.id}` : "任务详情"} · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <a class="back" href={`${base}/jobs`}>← 返回任务列表</a>
    <h1>任务详情</h1>
    {#if job}
      <div class="title-meta">
        <code>#{job.id}</code>
        <StatusBadge status={job.status} />
        <span class="muted">{job.type}</span>
      </div>
    {/if}
  </div>
  {#if job}
    <button class="refresh" type="button" onclick={refresh} disabled={loading}>
      {loading ? "加载中…" : "刷新"}
    </button>
  {/if}
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}

{#if loading && !job}
  <p class="muted">正在加载任务详情…</p>
{:else if job}
  <section class="card">
    <h2>任务信息</h2>
    <dl>
      <dt>ID</dt>
      <dd><code>{job.id}</code></dd>
      <dt>类型</dt>
      <dd><code>{job.type}</code></dd>
      <dt>Key</dt>
      <dd><code>{job.key}</code></dd>
      <dt>状态</dt>
      <dd><StatusBadge status={job.status} /></dd>
      <dt>尝试次数</dt>
      <dd>{job.attempts}</dd>
      <dt>计划运行时间</dt>
      <dd>{formatDate(job.run_after)}</dd>
      <dt>锁定者</dt>
      <dd>{display(job.locked_by)}</dd>
      <dt>创建时间</dt>
      <dd>{formatDate(job.created_at)}</dd>
    </dl>
    {#if job.error}
      <h3>错误</h3>
      <pre class="error-text">{job.error}</pre>
    {/if}
  </section>

  <section class="card">
    <div class="card-head">
      <h2>证据文件</h2>
      <span class="muted">{evidence.length} 个文件</span>
    </div>

    {#if evidenceError}
      <p class="error" role="alert">{evidenceError}</p>
    {/if}

    {#if evidence.length === 0 && !evidenceError}
      <p class="muted">该任务没有记录证据文件。</p>
    {:else if evidence.length > 0}
      <ul class="evidence-list">
        {#each evidence as item (item.id)}
          <li class="evidence">
            <div class="evidence-head">
              <span class="kind">{item.kind}</span>
              <div class="evidence-actions">
                <a href={evidenceHref(item)} target="_blank" rel="noreferrer">
                  {item.kind === "html" ? "查看" : "打开"}
                </a>
                <a href={evidenceHref(item)} download>下载</a>
              </div>
            </div>
            <dl>
              <dt>来源 URL</dt>
              <dd>
                <a href={item.url} target="_blank" rel="noreferrer">{item.url}</a>
              </dd>
              <dt>SHA256</dt>
              <dd><code class="sha">{item.sha256}</code></dd>
            </dl>
            {#if isImage(item)}
              <img
                class="preview"
                src={evidenceHref(item)}
                alt={`证据截图 ${item.kind}`}
                loading="lazy"
              />
            {/if}
          </li>
        {/each}
      </ul>
    {/if}
  </section>
{/if}

<style>
  .header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 24px;
  }

  .back {
    display: inline-block;
    margin-bottom: 8px;
    font-size: 13px;
    text-decoration: none;
  }

  h1 {
    font-size: 24px;
    letter-spacing: -0.02em;
  }

  .title-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    margin-top: 6px;
    font-size: 13px;
  }

  .title-meta code {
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
    margin-bottom: 16px;
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .card-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 12px;
  }

  h2 {
    margin-bottom: 12px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  .card-head h2 {
    margin-bottom: 0;
  }

  h3 {
    margin: 16px 0 6px;
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
  }

  dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 8px 16px;
    margin: 0;
  }

  dt {
    color: var(--muted);
  }

  dd {
    margin: 0;
    min-width: 0;
    overflow-wrap: anywhere;
  }

  code {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 13px;
  }

  .error-text {
    margin: 0;
    padding: 12px 14px;
    overflow: auto;
    border: 1px solid #f0c4c0;
    border-radius: 8px;
    background: #fdf1f0;
    color: var(--danger);
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  .evidence-list {
    display: flex;
    flex-direction: column;
    gap: 12px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .evidence {
    padding: 14px 16px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fbfcfd;
  }

  .evidence-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 10px;
  }

  .kind {
    padding: 2px 9px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: #f3f4f6;
    font-size: 12px;
    font-weight: 600;
  }

  .evidence-actions {
    display: flex;
    gap: 14px;
    font-size: 13px;
  }

  .sha {
    font-size: 12px;
    word-break: break-all;
  }

  .preview {
    display: block;
    max-width: 100%;
    max-height: 320px;
    margin-top: 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    object-fit: contain;
    background: #fff;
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
