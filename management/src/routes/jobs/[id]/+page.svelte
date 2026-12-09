<script lang="ts">
  import { base } from "$app/paths";
  import { page } from "$app/state";
  import { api } from "$lib/api";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  interface JobResult {
    outcome?: string;
    message?: string;
    version?: string | null;
    status?: string;
    published?: boolean;
    hits?: number;
    required_hits?: number;
    catalog_version?: string;
    site?: string | null;
    reasons?: string[];
    stale_marked?: number;
    request_id?: string;
    analysis_id?: string;
    stats?: Record<string, number>;
    download?: {
      type?: string;
      url?: string | null;
      size?: number | null;
      sha256?: string | null;
    };
    gate?: {
      publish?: boolean;
      status?: string;
      reasons?: string[];
      persist?: boolean;
      download_type?: string;
    } | null;
  }

  interface JobApp {
    key: string;
    display_name: string;
    status: string;
    official_site: string | null;
    last_run_at: string | null;
  }

  interface JobRelease {
    id: number;
    version: string | null;
    published: boolean;
    first_seen_at: string;
    verified_at: string;
    source_url: string;
  }

  interface JobDetail {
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
    locked_by: string | null;
    locked_at: string | null;
    payload: Record<string, unknown>;
    result: JobResult;
    evidence_count: number;
    app: JobApp | null;
    release: JobRelease | null;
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

  const outcomeLabels: Record<string, string> = {
    published: "已发布",
    persisted: "已写入版本记录",
    gated: "被门控拒绝",
    unresolved: "没有找到官网",
    rejected: "官网未通过校验",
    missing_app: "应用不存在",
    missing_request: "提交记录不存在",
    missing_analysis: "分析记录不存在",
    robots_disallowed: "站点禁止抓取",
    hash_updated: "已补算哈希",
    expired: "已完成过期清理",
    skipped: "已跳过",
    completed: "已完成",
    parsed: "解析完成",
    failed: "执行失败",
    queued: "排队中",
    saved: "已保存",
    adopted: "已采纳",
  };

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

  function appHref(key: string): string {
    return `${base}/apps/${key.split("/").map(encodeURIComponent).join("/")}`;
  }

  function formatDate(value: string | null): string {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function formatBytes(value: number | null | undefined): string {
    if (!value || value <= 0) return "—";
    if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
    if (value >= 1024) return `${Math.round(value / 1024)} KB`;
    return `${value} B`;
  }

  function display(value: string | null | undefined): string {
    return value && value.length > 0 ? value : "—";
  }

  function downloadType(value: string | undefined): string {
    if (value === "direct") return "直链文件";
    if (value === "landing") return "落地页（非直链）";
    return display(value);
  }

  function outcome(value: string | undefined): string {
    if (!value) return "—";
    return outcomeLabels[value] ?? value;
  }

  function resultTone(value: string | undefined): string {
    if (!value) return "muted";
    if (["published", "persisted", "hash_updated", "expired", "completed", "parsed", "saved", "adopted"].includes(value)) {
      return "ok";
    }
    if (["gated", "unresolved", "rejected", "missing_app", "failed", "robots_disallowed"].includes(value)) {
      return "danger";
    }
    return "muted";
  }

  function hasResult(result: JobResult): boolean {
    return Boolean(result && (result.message || result.outcome || result.version));
  }

  function rawPayload(payload: Record<string, unknown>): string {
    const copy = { ...payload };
    delete copy.result;
    delete copy.duration_ms;
    delete copy.finished_at;
    return JSON.stringify(copy, null, 2);
  }
</script>

<svelte:head>
  <title>{job ? `${job.type_label} #${job.id}` : "任务详情"} · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <a class="back" href={`${base}/jobs`}>← 返回任务列表</a>
    <h1>{job ? `${job.type_label} #${job.id}` : "任务详情"}</h1>
    {#if job}
      <p class="subtitle">{job.type_description || job.type}</p>
      <div class="title-meta">
        <code>{job.type}</code>
        <StatusBadge status={job.status} />
        {#if job.app}
          <a class="app-link" href={appHref(job.app.key)}>{job.app.display_name}</a>
        {:else if job.key === "__maintenance__"}
          <span class="muted">系统维护任务</span>
        {/if}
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
  <section class="card result-card">
    <div class="card-head">
      <h2>执行结果</h2>
      <span class="outcome" class:ok={resultTone(job.result.outcome) === "ok"} class:danger={resultTone(job.result.outcome) === "danger"}>
        {outcome(job.result.outcome)}
      </span>
    </div>

    {#if hasResult(job.result)}
      <p class="result-message">{job.result.message ?? job.summary}</p>

      <dl class="result-grid">
        {#if job.result.version}
          <dt>提取版本</dt>
          <dd><strong>{job.result.version}</strong></dd>
        {/if}
        {#if job.result.published !== undefined}
          <dt>是否发布</dt>
          <dd>{job.result.published ? "已发布到签名目录" : "未发布"}</dd>
        {/if}
        {#if job.result.hits !== undefined}
          <dt>连续命中</dt>
          <dd>{job.result.hits} / {job.result.required_hits ?? "—"}</dd>
        {/if}
        {#if job.result.status}
          <dt>应用状态</dt>
          <dd><StatusBadge status={job.result.status} /></dd>
        {/if}
        {#if job.result.catalog_version}
          <dt>目录版本</dt>
          <dd><code>{job.result.catalog_version}</code></dd>
        {/if}
        {#if job.result.site}
          <dt>站点</dt>
          <dd><a href={job.result.site} target="_blank" rel="noreferrer">{job.result.site}</a></dd>
        {/if}
        {#if job.result.stale_marked !== undefined}
          <dt>标记过期</dt>
          <dd>{job.result.stale_marked} 个应用</dd>
        {/if}
        {#if job.result.download}
          <dt>下载类型</dt>
          <dd>{downloadType(job.result.download.type)}</dd>
          {#if job.result.download.url}
            <dt>下载链接</dt>
            <dd>
              <a href={job.result.download.url} target="_blank" rel="noreferrer">
                {job.result.download.url}
              </a>
            </dd>
          {/if}
          {#if job.result.download.size}
            <dt>文件大小</dt>
            <dd>{formatBytes(job.result.download.size)}</dd>
          {/if}
          {#if job.result.download.sha256}
            <dt>SHA256</dt>
            <dd><code class="sha">{job.result.download.sha256}</code></dd>
          {/if}
        {/if}
        {#if job.result.stats}
          {#each Object.entries(job.result.stats) as [name, count]}
            <dt>{name}</dt>
            <dd>{count}</dd>
          {/each}
        {/if}
      </dl>

      {#if job.result.reasons?.length}
        <h3>门控原因</h3>
        <ul class="reasons">
          {#each job.result.reasons as reason}
            <li>{reason}</li>
          {/each}
        </ul>
      {/if}
    {:else if job.status === "queued"}
      <p class="result-message muted">任务还没有执行，计划运行时间：{formatDate(job.run_after)}</p>
    {:else if job.status === "running"}
      <p class="result-message muted">任务正在执行中，完成后这里会显示结果。</p>
    {:else}
      <p class="result-message muted">这条任务没有记录结构化结果（旧任务）。可以查看下方错误和证据文件。</p>
    {/if}
  </section>

  <section class="card">
    <h2>任务内容</h2>
    <dl>
      <dt>任务</dt>
      <dd>{job.type_label} <code>{job.type}</code></dd>
      <dt>作用对象</dt>
      <dd>
        {#if job.app}
          <a href={appHref(job.app.key)}>{job.app.display_name}</a>
          <span class="muted"> · <code>{job.app.key}</code></span>
        {:else if job.key === "__maintenance__"}
          系统维护（后台定时任务）
        {:else}
          <code>{job.key}</code>
        {/if}
      </dd>
      <dt>状态</dt>
      <dd><StatusBadge status={job.status} /></dd>
      <dt>尝试次数</dt>
      <dd>{job.attempts}</dd>
      <dt>创建时间</dt>
      <dd>{formatDate(job.created_at)}</dd>
      <dt>计划运行</dt>
      <dd>{formatDate(job.run_after)}</dd>
      <dt>完成时间</dt>
      <dd>{formatDate(job.finished_at)}</dd>
      <dt>耗时</dt>
      <dd>{job.duration_ms !== null && job.duration_ms !== undefined ? `${Math.round(job.duration_ms)} ms` : "—"}</dd>
      <dt>锁定者</dt>
      <dd>{display(job.locked_by)}</dd>
    </dl>
    {#if job.app}
      <h3>应用当前状态</h3>
      <dl>
        <dt>状态</dt>
        <dd><StatusBadge status={job.app.status} /></dd>
        <dt>官网</dt>
        <dd>
          {#if job.app.official_site}
            <a href={job.app.official_site} target="_blank" rel="noreferrer">{job.app.official_site}</a>
          {:else}
            —
          {/if}
        </dd>
        <dt>最近抓取</dt>
        <dd>{formatDate(job.app.last_run_at)}</dd>
      </dl>
    {/if}
  </section>

  {#if job.release}
    <section class="card">
      <h2>最新版本记录</h2>
      <dl>
        <dt>版本</dt>
        <dd>{display(job.release.version)}</dd>
        <dt>发布状态</dt>
        <dd>{job.release.published ? "已发布" : "未发布（等待连续命中）"}</dd>
        <dt>首次发现</dt>
        <dd>{formatDate(job.release.first_seen_at)}</dd>
        <dt>来源</dt>
        <dd><a href={job.release.source_url} target="_blank" rel="noreferrer">{job.release.source_url}</a></dd>
      </dl>
    </section>
  {/if}

  {#if job.error}
    <section class="card">
      <h2>错误</h2>
      <pre class="error-text">{job.error}</pre>
    </section>
  {/if}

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

  {#if Object.keys(job.payload ?? {}).length > 0}
    <details class="card raw">
      <summary>原始任务数据</summary>
      <pre>{rawPayload(job.payload)}</pre>
    </details>
  {/if}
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

  .subtitle {
    margin: 4px 0 0;
    color: var(--muted);
    font-size: 13px;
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

  .app-link {
    font-weight: 600;
    text-decoration: none;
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

  .result-card {
    border-left: 3px solid var(--border);
  }

  .result-message {
    margin: 0 0 14px;
    font-size: 15px;
    font-weight: 500;
    line-height: 1.5;
  }

  .result-message.muted {
    color: var(--muted);
    font-weight: 400;
  }

  .outcome {
    padding: 2px 10px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 11.5px;
    font-weight: 600;
  }

  .outcome.ok {
    border-color: #b7e1c8;
    background: var(--success-soft);
    color: var(--success);
  }

  .outcome.danger {
    border-color: #f0c4c0;
    background: var(--danger-soft);
    color: var(--danger);
  }

  .result-grid {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 8px 16px;
    margin: 0;
  }

  .reasons {
    margin: 0;
    padding-left: 18px;
    color: var(--danger);
    font-size: 12.5px;
    line-height: 1.6;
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

  .sha {
    font-size: 12px;
    word-break: break-all;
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

  .raw summary {
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }

  .raw pre {
    margin: 12px 0 0;
    padding: 12px 14px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fbfcfd;
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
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

    .card {
      padding: 16px;
    }

    dl,
    .result-grid {
      grid-template-columns: 1fr;
      gap: 3px;
    }

    dt {
      margin-top: 8px;
      font-size: 11.5px;
      font-weight: 600;
    }

    .card-head {
      flex-wrap: wrap;
      gap: 8px;
    }

    .evidence-head {
      flex-wrap: wrap;
    }
  }
</style>
