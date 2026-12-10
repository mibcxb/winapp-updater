<script lang="ts">
  import { onMount } from "svelte";
  import { base } from "$app/paths";
  import { api } from "$lib/api";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  interface SiteRequest {
    request_id: string;
    status: string;
    display_name: string;
    publisher: string | null;
    product_name: string | null;
    exe_name: string | null;
    version: string | null;
    url: string;
    result: Record<string, unknown>;
    note: string;
    error: string | null;
    created_at: string;
  }

  interface SiteRequestList {
    items: SiteRequest[];
  }

  const statuses = [
    "pending",
    "parsing",
    "parsed",
    "failed",
    "approved",
    "rejected",
  ];

  let status = $state("");
  let items = $state<SiteRequest[]>([]);
  let loading = $state(true);
  let error = $state("");
  let actionError = $state("");
  let message = $state("");
  let expanded = $state<string | null>(null);
  let notes = $state<Record<string, string>>({});
  let acting = $state<string | null>(null);

  async function load() {
    loading = true;
    error = "";
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    try {
      const data = await api<SiteRequestList>(
        `/site-requests${params.size > 0 ? `?${params.toString()}` : ""}`,
      );
      items = data.items;
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
    } finally {
      loading = false;
    }
  }

  function handleStatusChange(event: Event) {
    status = (event.currentTarget as HTMLSelectElement).value;
    expanded = null;
    void load();
  }

  function toggle(requestId: string) {
    expanded = expanded === requestId ? null : requestId;
  }

  function noteFor(requestId: string): string {
    return notes[requestId] ?? "";
  }

  function updateNote(requestId: string, value: string) {
    notes = { ...notes, [requestId]: value };
  }

  function canApprove(item: SiteRequest): boolean {
    return item.status === "parsed";
  }

  function canReject(item: SiteRequest): boolean {
    return item.status !== "approved" && item.status !== "rejected";
  }

  async function decide(item: SiteRequest, action: "approve" | "reject") {
    if (action === "approve" && !canApprove(item)) return;
    if (action === "reject" && !canReject(item)) return;

    const verb = action === "approve" ? "批准" : "拒绝";
    const detail =
      action === "approve"
        ? "批准后将创建或更新对应应用，并提交刷新任务。"
        : "拒绝后该提交将进入最终状态，无法再次处理。";
    if (!confirm(`确定${verb}“${item.display_name}”吗？\n\n${detail}`)) return;

    acting = `${action}:${item.request_id}`;
    actionError = "";
    message = "";
    try {
      const note = noteFor(item.request_id).trim();
      const result = await api<{ ok: boolean; key?: string }>(
        `/site-requests/${encodeURIComponent(item.request_id)}/${action}`,
        {
          method: "POST",
          body: JSON.stringify({ note }),
        },
      );
      message =
        action === "approve"
          ? `已批准“${item.display_name}”${result.key ? `，应用 key：${result.key}` : ""}。`
          : `已拒绝“${item.display_name}”。`;
      await load();
    } catch (err) {
      actionError = err instanceof Error ? err.message : `${verb}失败`;
    } finally {
      acting = null;
    }
  }

  function isEmptyResult(result: Record<string, unknown>): boolean {
    return Object.keys(result ?? {}).length === 0;
  }

  function isAutoApproved(item: SiteRequest): boolean {
    return item.result?.auto_approved === true;
  }

  function formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function display(value: string | null): string {
    return value && value.length > 0 ? value : "—";
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>用户提交 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>用户提交</h1>
    <p class="subtitle">审核用户提交的软件收录申请，批准后会自动创建应用并刷新。</p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

<div class="filters">
  <label for="request-status">状态</label>
  <select id="request-status" bind:value={status} onchange={handleStatusChange}>
    <option value="">全部状态</option>
    {#each statuses as value}
      <option value={value}>{value}</option>
    {/each}
  </select>
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}
{#if actionError}
  <p class="error" role="alert">{actionError}</p>
{/if}
{#if message}
  <p class="notice" role="status">{message}</p>
{/if}

{#if loading && items.length === 0}
  <p class="muted">正在加载用户提交…</p>
{:else if items.length === 0}
  <p class="muted">没有符合条件的用户提交。</p>
{:else}
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>显示名称</th>
          <th>发行商</th>
          <th>版本</th>
          <th>状态</th>
          <th>提交时间</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        {#each items as item (item.request_id)}
          <tr class="summary" class:open={expanded === item.request_id}>
            <td data-label="显示名称">
              <button
                class="name"
                type="button"
                onclick={() => toggle(item.request_id)}
                aria-expanded={expanded === item.request_id}
              >
                {item.display_name}
              </button>
              {#if isAutoApproved(item)}
                <span class="auto-tag">GitHub 自动</span>
              {/if}
            </td>
            <td data-label="发行商">{display(item.publisher)}</td>
            <td data-label="版本">{display(item.version)}</td>
            <td data-label="状态"><StatusBadge status={item.status} /></td>
            <td data-label="提交时间">{formatDate(item.created_at)}</td>
            <td class="toggle-cell" data-label="">
              {#if canApprove(item)}
                <button
                  class="approve-inline"
                  type="button"
                  onclick={() => void decide(item, "approve")}
                  disabled={acting !== null}
                >
                  {acting === `approve:${item.request_id}` ? "批准中…" : "批准"}
                </button>
              {/if}
              <button type="button" onclick={() => toggle(item.request_id)}>
                {expanded === item.request_id ? "收起" : "详情"}
              </button>
            </td>
          </tr>
          {#if expanded === item.request_id}
            <tr class="detail-row">
              <td colspan="6">
                <div class="detail">
                  <dl>
                    <dt>请求 ID</dt>
                    <dd><code>{item.request_id}</code></dd>
                    <dt>产品名</dt>
                    <dd>{display(item.product_name)}</dd>
                    <dt>可执行文件</dt>
                    <dd>{display(item.exe_name)}</dd>
                    <dt>提交 URL</dt>
                    <dd>
                      <a href={item.url} target="_blank" rel="noreferrer">{item.url}</a>
                    </dd>
                    <dt>备注</dt>
                    <dd>{display(item.note)}</dd>
                  </dl>

                  {#if item.error}
                    <p class="inline-error" role="alert">{item.error}</p>
                  {/if}

                  <h3>解析结果</h3>
                  {#if isEmptyResult(item.result)}
                    <p class="muted">暂无解析结果。</p>
                  {:else}
                    <pre class="json">{JSON.stringify(item.result, null, 2)}</pre>
                  {/if}

                  <div class="decision">
                    <label for={`note-${item.request_id}`}>处理备注（可选）</label>
                    <textarea
                      id={`note-${item.request_id}`}
                      rows="2"
                      value={noteFor(item.request_id)}
                      placeholder="填写批准或拒绝的原因"
                      oninput={(event) =>
                        updateNote(
                          item.request_id,
                          (event.currentTarget as HTMLTextAreaElement).value,
                        )}
                      disabled={acting !== null}
                    ></textarea>
                    <div class="actions">
                      <button
                        class="primary"
                        type="button"
                        onclick={() => void decide(item, "approve")}
                        disabled={!canApprove(item) || acting !== null}
                      >
                        {acting === `approve:${item.request_id}` ? "批准中…" : "批准"}
                      </button>
                      <button
                        class="danger"
                        type="button"
                        onclick={() => void decide(item, "reject")}
                        disabled={!canReject(item) || acting !== null}
                      >
                        {acting === `reject:${item.request_id}` ? "拒绝中…" : "拒绝"}
                      </button>
                      {#if !canApprove(item)}
                        <span class="muted">只有已解析（parsed）的提交可以批准。</span>
                      {/if}
                    </div>
                  </div>
                </div>
              </td>
            </tr>
          {/if}
        {/each}
      </tbody>
    </table>
  </div>
{/if}

<p class="muted foot">
  共 {items.length} 条记录。需要 Cookie 鉴权，批准/拒绝会写入审计日志。
  <a href={`${base}/audit`}>查看审计</a>
</p>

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
    align-items: center;
    gap: 10px;
    margin-bottom: 18px;
  }

  .filters label {
    color: var(--muted);
    font-size: 13px;
  }

  select {
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    outline: none;
  }

  select:focus,
  textarea:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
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

  .summary.open {
    background: #fbfcfe;
  }

  .name {
    padding: 0;
    border: none;
    background: none;
    color: var(--accent);
    font-weight: 600;
    text-align: left;
  }

  .name:hover {
    text-decoration: underline;
  }

  .auto-tag {
    margin-left: 6px;
    padding: 1px 7px;
    border: 1px solid #b7e1c8;
    border-radius: 999px;
    background: var(--success-soft);
    color: var(--success);
    font-size: 10.5px;
    font-weight: 600;
    white-space: nowrap;
  }

  .toggle-cell {
    text-align: right;
    white-space: nowrap;
  }

  .toggle-cell button + button {
    margin-left: 6px;
  }

  .toggle-cell .approve-inline {
    border-color: var(--accent);
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }

  .toggle-cell .approve-inline:hover:not(:disabled) {
    border-color: var(--accent-strong);
    background: var(--accent-strong);
    color: #fff;
  }

  .toggle-cell button {
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: 7px;
    background: var(--surface);
    color: var(--muted);
    font-size: 12px;
  }

  .toggle-cell button:hover {
    border-color: var(--accent);
    color: var(--accent);
  }

  .detail-row td {
    background: #fbfcfe;
    padding: 0;
  }

  .detail {
    padding: 18px 22px 22px;
    border-top: 1px dashed var(--border);
  }

  dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 8px 16px;
    margin: 0 0 16px;
  }

  dt {
    color: var(--muted);
  }

  dd {
    margin: 0;
    min-width: 0;
    overflow-wrap: anywhere;
  }

  h3 {
    margin: 16px 0 6px;
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
  }

  .json {
    max-height: 240px;
    margin: 0;
    padding: 12px 14px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fafbfc;
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  .decision {
    max-width: 640px;
    margin-top: 18px;
    padding-top: 16px;
    border-top: 1px solid var(--border);
  }

  label {
    display: block;
    margin-bottom: 6px;
    color: var(--muted);
    font-size: 13px;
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

  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    margin-top: 12px;
  }

  .actions button {
    padding: 8px 18px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
    font-weight: 600;
  }

  .actions button.primary {
    border-color: var(--accent);
    background: var(--accent);
    color: #fff;
  }

  .actions button.danger {
    border-color: #e0a29b;
    background: #fff;
    color: var(--danger);
  }

  .actions button.danger:hover:not(:disabled) {
    background: #fdf1f0;
  }

  .actions button:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .inline-error {
    margin: 0 0 12px;
    padding: 8px 12px;
    border: 1px solid #f0c4c0;
    border-radius: 8px;
    background: #fdf1f0;
    color: var(--danger);
    font-size: 13px;
  }

  .muted {
    margin: 0;
    color: var(--muted);
  }

  .foot {
    margin-top: 14px;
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

  .notice {
    border: 1px solid #b7e1c8;
    background: #eaf7ef;
    color: var(--success);
  }

  @media (max-width: 900px) {
    .header {
      flex-direction: column;
      gap: 12px;
    }

    .filters {
      flex-direction: column;
      align-items: stretch;
    }

    .filters select {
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

    tbody tr.summary {
      margin-bottom: 10px;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: var(--surface);
      box-shadow: var(--shadow-sm);
      overflow: hidden;
    }

    tbody tr.summary.open {
      margin-bottom: 0;
      border-bottom-left-radius: 0;
      border-bottom-right-radius: 0;
    }

    tbody tr.summary td {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      padding: 8px 14px;
      border-bottom: 1px dashed var(--border);
      text-align: left;
    }

    tbody tr.summary td:last-child {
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

    .toggle-cell {
      text-align: right;
    }

    tr.detail-row {
      margin-bottom: 10px;
      border: 1px solid var(--border);
      border-top: 0;
      border-radius: 0 0 var(--radius) var(--radius);
      background: #fbfcfe;
      overflow: hidden;
    }

    tr.detail-row td {
      display: block;
      padding: 0;
    }

    .detail {
      padding: 14px 16px 18px;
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

    .decision {
      max-width: none;
    }

    .actions button {
      flex: 1;
    }
  }
</style>
