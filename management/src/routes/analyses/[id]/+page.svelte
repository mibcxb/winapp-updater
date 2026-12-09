<script lang="ts">
  import { base } from "$app/paths";
  import { page } from "$app/state";
  import { api } from "$lib/api";
  import type { Analysis } from "$lib/types";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  interface EvidenceItem {
    id: number;
    kind: string;
    url: string;
    sha256: string;
  }

  interface EvidenceList {
    items: EvidenceItem[];
  }

  const modes = [
    { value: "publish", label: "发布" },
    { value: "save", label: "仅保存" },
    { value: "manual_verify", label: "人工确认" },
    { value: "force", label: "强制" },
  ];

  let analysis = $state<Analysis | null>(null);
  let evidence = $state<EvidenceItem[]>([]);
  let loading = $state(true);
  let error = $state("");
  let evidenceError = $state("");
  let message = $state("");

  let mode = $state("publish");
  let note = $state("");
  let allowHost = $state(false);
  let adopting = $state(false);

  let rejectNote = $state("");
  let rejecting = $state(false);

  let createdKey = $state("");
  let existingKey = $state("");
  let newKey = $state("");
  let newDisplayName = $state("");
  let newSite = $state("");
  let createBusy = $state(false);

  const result = $derived(analysis?.result ?? null);
  const gate = $derived(result?.gate ?? null);
  const forceDisabledReason = $derived.by(() => {
    if (!gate) return "";
    if (gate.persist === false) {
      return "Gate 未允许持久化（persist=false），无法使用强制采纳。";
    }
    if (gate.publish === true) {
      return "Gate 已允许发布（publish=true），无法使用强制采纳（要求持久化且不发布）。";
    }
    return "";
  });
  const forceDisabled = $derived(forceDisabledReason.length > 0);
  const manualVerifyDisabled = $derived(gate?.persist === false);
  const canAdopt = $derived(analysis?.status === "parsed");
  const canReject = $derived(
    analysis?.status === "parsed" || analysis?.status === "saved",
  );
  const urlWithoutApp = $derived(
    analysis?.target_type === "url" && !analysis.app_key && !createdKey,
  );
  const adoptKey = $derived(
    existingKey.trim() || analysis?.app_key || createdKey,
  );
  const needsApp = $derived(urlWithoutApp && adoptKey.length === 0);

  $effect(() => {
    const id = page.params.id;
    if (!id) return;
    void load(id);

    const timer = setInterval(() => {
      if (
        analysis &&
        !analysis.error &&
        (analysis.status === "queued" || analysis.status === "running")
      ) {
        void load(id, true);
      }
    }, 3000);

    return () => clearInterval(timer);
  });

  // Adoptions that the gate/serving rules cannot satisfy fall back to publish.
  $effect(() => {
    if (
      (mode === "force" && forceDisabled) ||
      (mode === "manual_verify" && manualVerifyDisabled)
    ) {
      mode = "publish";
    }
  });

  async function load(id: string, silent = false) {
    if (!silent) loading = true;
    evidenceError = "";
    try {
      const detail = await api<Analysis>(`/analyses/${id}`);
      analysis = detail;
      if (
        detail.target_type === "url" &&
        !detail.app_key &&
        !newSite &&
        detail.url
      ) {
        newSite = detail.url;
      }
      if (detail.job_id) {
        try {
          const data = await api<EvidenceList>(
            `/jobs/${detail.job_id}/evidence`,
          );
          evidence = data.items;
        } catch (err) {
          evidence = [];
          evidenceError =
            err instanceof Error ? err.message : "证据加载失败";
        }
      } else {
        evidence = [];
      }
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
      if (!silent) analysis = null;
    } finally {
      if (!silent) loading = false;
    }
  }

  function refresh() {
    if (analysis) void load(analysis.id);
  }

  async function adoptWithKey(key: string | null): Promise<boolean> {
    if (!analysis) return false;
    if (!canAdopt) {
      error = "只有已解析（parsed）的分析可以采纳。";
      return false;
    }
    if (mode === "force" && forceDisabled) {
      error = forceDisabledReason || "当前 Gate 判定不允许强制采纳。";
      return false;
    }
    if (mode === "manual_verify" && manualVerifyDisabled) {
      error = "Gate 未允许持久化（persist=false），无法使用人工确认。";
      return false;
    }
    if ((mode === "manual_verify" || mode === "force") && !note.trim()) {
      error = `${mode === "manual_verify" ? "人工确认" : "强制"}模式必须填写说明（note）。`;
      return false;
    }
    const targetKey = key ?? analysis.app_key;
    if (!targetKey) {
      error = "该 URL 分析还没有关联应用，请先创建应用。";
      return false;
    }

    adopting = true;
    error = "";
    message = "";
    try {
      const response = await api<{
        app_key: string;
        status: string;
        adopted_mode: string;
        catalog_version: string | null;
      }>(`/analyses/${analysis.id}/adopt`, {
        method: "POST",
        body: JSON.stringify({
          mode,
          note: note.trim(),
          allow_host: allowHost,
          app_key: targetKey,
        }),
      });
      message =
        `已采纳为 ${response.adopted_mode}，应用 ${response.app_key} 状态为 ${response.status}。` +
        (response.catalog_version
          ? `目录版本：${response.catalog_version}。`
          : "");
      await load(analysis.id);
      return true;
    } catch (err) {
      error = err instanceof Error ? err.message : "采纳失败";
      return false;
    } finally {
      adopting = false;
    }
  }

  async function adopt() {
    if (!analysis) return;
    await adoptWithKey(existingKey.trim() || analysis.app_key || createdKey || null);
  }

  async function createAppAndAdopt(event: SubmitEvent) {
    event.preventDefault();
    if (!analysis || createBusy) return;
    if (!newKey.trim() || !newDisplayName.trim() || !newSite.trim()) {
      error = "请填写应用 key、显示名称和官网地址。";
      return;
    }

    createBusy = true;
    error = "";
    message = "";
    let created: { key: string } | null = null;
    try {
      created = await api<{ key: string }>("/apps", {
        method: "POST",
        body: JSON.stringify({
          key: newKey.trim(),
          display_name: newDisplayName.trim(),
          official_site: newSite.trim(),
        }),
      });
      createdKey = created.key;
    } catch (err) {
      error = err instanceof Error ? err.message : "创建应用失败";
    } finally {
      createBusy = false;
    }

    if (!created) return;

    const adopted = await adoptWithKey(created.key);
    if (!adopted) {
      error = `应用 ${created.key} 已创建，但采纳失败：${error}`;
    }
  }

  async function reject() {
    if (!analysis) return;
    if (!canReject) {
      error = "只有 parsed 或 saved 状态的分析可以拒绝。";
      return;
    }
    rejecting = true;
    error = "";
    message = "";
    try {
      await api<{ ok: boolean }>(`/analyses/${analysis.id}/reject`, {
        method: "POST",
        body: JSON.stringify({ note: rejectNote.trim() }),
      });
      message = "已拒绝该分析。";
      await load(analysis.id);
    } catch (err) {
      error = err instanceof Error ? err.message : "拒绝失败";
    } finally {
      rejecting = false;
    }
  }

  function appHref(key: string): string {
    return `${base}/apps/${key.split("/").map(encodeURIComponent).join("/")}`;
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

  function formatSize(value: number | null | undefined): string {
    if (typeof value !== "number") return "—";
    if (value < 1024) return `${value} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let amount = value / 1024;
    let index = 0;
    while (amount >= 1024 && index < units.length - 1) {
      amount /= 1024;
      index += 1;
    }
    return `${amount.toFixed(amount >= 10 ? 1 : 2)} ${units[index]}`;
  }

  function formatConfidence(value: number | null | undefined): string {
    if (typeof value !== "number") return "—";
    return `${(value * 100).toFixed(0)}%`;
  }

  function display(value: string | null | undefined): string {
    return value && value.length > 0 ? value : "—";
  }
</script>

<svelte:head>
  <title>分析详情 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <a class="back" href={`${base}/analyses`}>← 返回分析列表</a>
    <h1>分析详情</h1>
    {#if analysis}
      <div class="title-meta">
        <code>{analysis.id}</code>
        <StatusBadge status={analysis.status} />
        {#if analysis.adopted_mode}
          <span class="muted">采纳方式：{analysis.adopted_mode}</span>
        {/if}
      </div>
    {/if}
  </div>
  {#if analysis}
    <button
      class="refresh"
      type="button"
      onclick={refresh}
      disabled={loading}
    >
      {loading ? "加载中…" : "刷新"}
    </button>
  {/if}
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}
{#if message}
  <p class="notice" role="status">{message}</p>
{/if}

{#if loading && !analysis}
  <p class="muted">正在加载分析详情…</p>
{:else if analysis}
  <section class="card">
    <h2>目标</h2>
    <dl>
      <dt>类型</dt>
      <dd>{analysis.target_type}</dd>
      <dt>应用</dt>
      <dd>
        {#if analysis.app_key}
          <a href={appHref(analysis.app_key)}>{analysis.app_key}</a>
        {:else}
          <span class="muted">未关联应用</span>
        {/if}
      </dd>
      <dt>URL</dt>
      <dd>
        {#if analysis.url}
          <a href={analysis.url} target="_blank" rel="noreferrer">{analysis.url}</a>
        {:else}
          <span class="muted">—</span>
        {/if}
      </dd>
      <dt>创建时间</dt>
      <dd>{formatDate(analysis.created_at)}</dd>
    </dl>
    {#if analysis.error}
      <p class="error inline" role="alert">{analysis.error}</p>
    {/if}
  </section>

  {#if analysis.status === "queued" && !analysis.error}
    <p class="muted status-note">分析排队中，页面会自动刷新。</p>
  {:else if analysis.status === "running"}
    <p class="muted status-note">分析运行中，页面会自动刷新。</p>
  {/if}

  {#if result && (gate || result.version || result.download_url)}
    <div class="grid">
      <section class="card">
        <h2>识别结果</h2>
        <dl>
          <dt>版本</dt>
          <dd class="mono">{display(result.version)}</dd>
          <dt>发布日期</dt>
          <dd>{display(result.release_date)}</dd>
          <dt>下载地址</dt>
          <dd>
            {#if result.download_url}
              <a href={result.download_url} target="_blank" rel="noreferrer">{result.download_url}</a>
            {:else}
              <span class="muted">—</span>
            {/if}
          </dd>
          <dt>架构</dt>
          <dd>{display(result.arch)}</dd>
          <dt>类型</dt>
          <dd>{display(result.kind)}</dd>
          <dt>大小</dt>
          <dd>{formatSize(result.size)}</dd>
          <dt>置信度</dt>
          <dd>{formatConfidence(result.confidence)}</dd>
          <dt>来源页面</dt>
          <dd>
            {#if result.source_url}
              <a href={result.source_url} target="_blank" rel="noreferrer">{result.source_url}</a>
            {:else}
              <span class="muted">—</span>
            {/if}
          </dd>
          <dt>SHA256</dt>
          <dd class="mono">{display(result.sha256)}</dd>
        </dl>
      </section>

      <section class="card">
        <h2>Gate 判定</h2>
        {#if gate}
          <dl>
            <dt>允许发布</dt>
            <dd>{gate.publish ? "是" : "否"}</dd>
            <dt>允许持久化</dt>
            <dd>{gate.persist ? "是" : "否"}</dd>
            <dt>判定状态</dt>
            <dd><StatusBadge status={gate.status} /></dd>
            <dt>下载类型</dt>
            <dd>{display(gate.download_type)}</dd>
          </dl>
          {#if gate.persist === false}
            <p class="warn" role="alert">
              Gate 未允许持久化（persist=false），manual_verify 与 force 均不可用。
            </p>
          {/if}
          <h3>原因</h3>
          {#if gate.reasons.length > 0}
            <ul class="reasons">
              {#each gate.reasons as reason}
                <li>{reason}</li>
              {/each}
            </ul>
          {:else}
            <p class="muted">无。</p>
          {/if}
        {:else}
          <p class="muted">尚未生成 Gate 判定。</p>
        {/if}
      </section>

      <section class="card wide">
        <h2>证据引用</h2>
        {#if result.evidence_quote}
          <blockquote>{result.evidence_quote}</blockquote>
        {:else}
          <p class="muted">无证据引用。</p>
        {/if}
      </section>
    </div>

    <section class="card">
      <div class="card-head">
        <h2>证据文件</h2>
        <span class="muted">{evidence.length} 个文件</span>
      </div>

      {#if evidenceError}
        <p class="error inline" role="alert">{evidenceError}</p>
      {/if}

      {#if evidence.length === 0 && !evidenceError}
        <p class="muted">该分析没有记录证据文件。</p>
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

    <section class="card">
      <h2>采纳</h2>
      {#if !canAdopt}
        <p class="muted">当前状态为 {analysis.status}，只有已解析（parsed）的分析可以采纳。</p>
      {:else}
        <div class="adopt-grid">
          <div class="field">
            <label for="adopt-mode">采纳方式</label>
            <select id="adopt-mode" bind:value={mode} disabled={adopting}>
              {#each modes as option}
                <option
                  value={option.value}
                  disabled={(option.value === "force" && forceDisabled) ||
                    (option.value === "manual_verify" && manualVerifyDisabled)}
                >
                  {option.label}（{option.value}）
                </option>
              {/each}
            </select>
          </div>

          <div class="field checkbox">
            <label>
              <input type="checkbox" bind:checked={allowHost} disabled={adopting} />
              允许下载主机（allow_host）
            </label>
          </div>
        </div>

        {#if analysis.target_type === "url"}
          <div class="field existing-key">
            <label for="existing-key">或填写已有应用 key</label>
            <input
              id="existing-key"
              type="text"
              bind:value={existingKey}
              placeholder="例如 vendor/product"
              disabled={adopting}
            />
          </div>
        {/if}

        {#if forceDisabled}
          <p class="warn">{forceDisabledReason}</p>
        {/if}
        {#if manualVerifyDisabled}
          <p class="warn">
            Gate 未允许持久化（persist=false），人工确认（manual_verify）不可用。
          </p>
        {/if}

        <label for="adopt-note">说明（manual_verify / force 必填）</label>
        <textarea id="adopt-note" rows="3" bind:value={note} disabled={adopting}></textarea>

        <div class="actions">
          <button
            class="primary"
            type="button"
            onclick={() => void adopt()}
            disabled={adopting || needsApp}
          >
            {adopting ? "采纳中…" : "采纳"}
          </button>
          {#if needsApp}
            <span class="muted">该 URL 分析还没有应用，请填写已有应用 key 或在下方创建应用。</span>
          {:else if adoptKey}
            <span class="muted">将采纳到应用 {adoptKey}。</span>
          {/if}
        </div>
      {/if}
    </section>

    {#if urlWithoutApp && canAdopt}
      <section class="card">
        <h2>从 URL 分析创建应用</h2>
        <p class="hint">创建应用后会自动使用当前采纳选项完成采纳。</p>
        <form class="create-form" onsubmit={createAppAndAdopt}>
          <div class="field">
            <label for="new-key">应用 key</label>
            <input id="new-key" type="text" bind:value={newKey} placeholder="例如 demo/app" disabled={createBusy} />
          </div>
          <div class="field">
            <label for="new-name">显示名称</label>
            <input id="new-name" type="text" bind:value={newDisplayName} disabled={createBusy} />
          </div>
          <div class="field grow">
            <label for="new-site">官网</label>
            <input id="new-site" type="url" bind:value={newSite} disabled={createBusy} />
          </div>
          <button type="submit" disabled={createBusy}>
            {createBusy ? "创建中…" : "创建应用并采纳"}
          </button>
        </form>
      </section>
    {/if}

    <section class="card">
      <h2>拒绝</h2>
      {#if !canReject}
        <p class="muted">只有 parsed 或 saved 状态的分析可以拒绝。</p>
      {:else}
        <label for="reject-note">拒绝说明（可选）</label>
        <textarea id="reject-note" rows="2" bind:value={rejectNote} disabled={rejecting}></textarea>
        <div class="actions">
          <button class="danger" type="button" onclick={() => void reject()} disabled={rejecting}>
            {rejecting ? "拒绝中…" : "拒绝分析"}
          </button>
        </div>
      {/if}
    </section>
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
    overflow-wrap: anywhere;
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
    grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr));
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

  .card.wide {
    grid-column: 1 / -1;
  }

  .card-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 12px;
  }

  .card-head h2 {
    margin-bottom: 0;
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

  h2 {
    margin-bottom: 12px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  h3 {
    margin: 14px 0 6px;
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

  .mono {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 13px;
  }

  .reasons {
    margin: 0;
    padding-left: 20px;
  }

  .reasons li {
    margin-bottom: 4px;
  }

  blockquote {
    margin: 0;
    padding: 12px 16px;
    border-left: 3px solid var(--accent);
    border-radius: 0 8px 8px 0;
    background: #fafbfc;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  .status-note {
    margin: 0 0 16px;
  }

  .adopt-grid {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 16px;
    margin-bottom: 12px;
  }

  .field {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .field.grow {
    flex: 1;
    min-width: 240px;
  }

  .field.existing-key {
    max-width: 360px;
    margin-bottom: 12px;
  }

  .field.checkbox {
    padding-bottom: 9px;
  }

  .checkbox label {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--text);
  }

  label {
    display: block;
    margin-bottom: 6px;
    color: var(--muted);
    font-size: 13px;
  }

  .checkbox label {
    margin-bottom: 0;
  }

  input[type="text"],
  input[type="url"],
  select,
  textarea {
    width: 100%;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
    outline: none;
  }

  input[type="checkbox"] {
    width: 15px;
    height: 15px;
    accent-color: var(--accent);
  }

  textarea {
    min-height: 66px;
    resize: vertical;
  }

  input:focus,
  select:focus,
  textarea:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .create-form {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 12px;
    margin-top: 12px;
  }

  .create-form .field {
    min-width: 180px;
  }

  .create-form button,
  .actions button {
    padding: 9px 18px;
    border: none;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }

  .create-form button:disabled,
  .actions button:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    margin-top: 12px;
  }

  .actions button.danger {
    border: 1px solid #e0a29b;
    background: #fff;
    color: var(--danger);
  }

  .actions button.danger:hover:not(:disabled) {
    background: #fdf1f0;
  }

  .hint {
    margin: 0;
    color: var(--muted);
    font-size: 13px;
  }

  .muted {
    margin: 0;
    color: var(--muted);
  }

  .warn {
    margin: 12px 0 0;
    padding: 8px 12px;
    border: 1px solid #f0d9a8;
    border-radius: 8px;
    background: #fdf6e6;
    color: var(--warning);
    font-size: 13px;
  }

  .error,
  .notice {
    margin: 0 0 16px;
    padding: 10px 14px;
    border-radius: 8px;
  }

  .error {
    border: 1px solid #f0c4c0;
    background: #fdf1f0;
    color: var(--danger);
  }

  .error.inline {
    margin: 12px 0 0;
  }

  .notice {
    border: 1px solid #b7e1c8;
    background: #eaf7ef;
    color: var(--success);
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

    .card {
      padding: 16px;
    }

    dl {
      grid-template-columns: 1fr;
      gap: 3px;
    }

    dt {
      margin-top: 8px;
      font-size: 11.5px;
      font-weight: 600;
    }

    .create-form {
      flex-direction: column;
      align-items: stretch;
    }

    .create-form .field {
      width: 100%;
      min-width: 0;
    }

    .create-form button,
    .actions button {
      width: 100%;
    }

    .actions {
      flex-direction: column;
      align-items: stretch;
    }
  }
</style>
