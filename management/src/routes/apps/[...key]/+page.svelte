<script lang="ts">
  import { goto } from "$app/navigation";
  import { base } from "$app/paths";
  import { page } from "$app/state";
  import { api } from "$lib/api";
  import type { AppDetail } from "$lib/types";
  import JsonEditor from "$lib/components/JsonEditor.svelte";
  import StatusBadge from "$lib/components/StatusBadge.svelte";

  let app = $state<AppDetail | null>(null);
  let loading = $state(true);
  let error = $state("");
  let actionError = $state("");
  let actionMessage = $state("");
  let busying = $state<string | null>(null);
  let note = $state("");
  let overrideValue = $state("{}");

  const hasOverride = $derived(app?.override != null);
  const history = $derived(app?.history ?? []);

  $effect(() => {
    const key = page.params.key;
    if (key) void load(key);
  });

  async function load(key: string) {
    loading = true;
    error = "";
    try {
      const detail = await api<AppDetail>(`/apps/${key}`);
      app = detail;
      note = detail.override?.note ?? "";
      overrideValue = JSON.stringify(detail.override?.patch ?? {}, null, 2);
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
      app = null;
    } finally {
      loading = false;
    }
  }

  async function runJob(kind: "refresh" | "hash" | "probe") {
    if (!app) return;
    busying = kind;
    actionError = "";
    actionMessage = "";
    try {
      const result = await api<{ job_id: string }>(
        `/apps/${app.key}/${kind}`,
        { method: "POST" },
      );
      const labels = { refresh: "刷新", hash: "哈希回填", probe: "版本探测" };
      actionMessage = `${labels[kind]}任务已提交（job ${result.job_id}）。`;
    } catch (err) {
      actionError = err instanceof Error ? err.message : "提交任务失败";
    } finally {
      busying = null;
    }
  }

  async function saveOverride(parsed: unknown) {
    if (!app) throw new Error("应用尚未加载");
    if (!note.trim()) throw new Error("请填写变更说明（note）。");
    actionError = "";
    actionMessage = "";
    await api<{ ok: boolean }>(`/apps/${app.key}/override`, {
      method: "PUT",
      body: JSON.stringify({ patch: parsed, note: note.trim() }),
    });
    actionMessage = "覆盖配置已保存。";
    await load(app.key);
  }

  async function deleteOverride() {
    if (!app) return;
    if (!confirm("确定删除该应用的覆盖配置吗？")) return;
    busying = "override";
    actionError = "";
    actionMessage = "";
    try {
      await api<{ ok: boolean }>(`/apps/${app.key}/override`, {
        method: "DELETE",
      });
      actionMessage = "覆盖配置已删除。";
      note = "";
      overrideValue = "{}";
      await load(app.key);
    } catch (err) {
      actionError = err instanceof Error ? err.message : "删除失败";
    } finally {
      busying = null;
    }
  }

  function analyze() {
    if (!app) return;
    void goto(`${base}/analyses?app=${encodeURIComponent(app.key)}`);
  }

  function formatDate(value: string | null): string {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function listValue(value: string[] | null | undefined): string {
    return value && value.length > 0 ? value.join("、") : "—";
  }
</script>

<svelte:head>
  <title>{app ? `${app.display_name} · 收录` : "应用详情"} · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <a class="back" href={`${base}/apps`}>← 返回收录列表</a>
    <h1>{app ? app.display_name : "应用详情"}</h1>
    {#if app}
      <div class="title-meta">
        <code>{app.key}</code>
        <StatusBadge status={app.status} />
      </div>
    {/if}
  </div>
  {#if app}
    <div class="actions">
      <button type="button" onclick={() => void runJob("refresh")} disabled={busying !== null}>
        {busying === "refresh" ? "提交中…" : "刷新"}
      </button>
      <button type="button" onclick={() => void runJob("hash")} disabled={busying !== null}>
        {busying === "hash" ? "提交中…" : "哈希回填"}
      </button>
      <button type="button" onclick={() => void runJob("probe")} disabled={busying !== null}>
        {busying === "probe" ? "提交中…" : "手动探测版本"}
      </button>
      <button class="primary" type="button" onclick={analyze}>AI 分析</button>
    </div>
  {/if}
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}
{#if actionError}
  <p class="error" role="alert">{actionError}</p>
{/if}
{#if actionMessage}
  <p class="notice" role="status">{actionMessage}</p>
{/if}

{#if app}
  <div class="grid">
    <section class="card">
      <h2>基本信息</h2>
      <dl>
        <dt>显示名称</dt>
        <dd>{app.display_name}</dd>
        <dt>状态</dt>
        <dd><StatusBadge status={app.status} /></dd>
        <dt>Tier</dt>
        <dd>{app.tier ?? "—"}</dd>
        <dt>官网</dt>
        <dd>
          {#if app.official_site}
            <a href={app.official_site} target="_blank" rel="noreferrer">{app.official_site}</a>
          {:else}
            <span class="muted">—</span>
          {/if}
        </dd>
        <dt>下载页</dt>
        <dd>
          {#if app.download_page}
            <a href={app.download_page} target="_blank" rel="noreferrer">{app.download_page}</a>
          {:else}
            <span class="muted">—</span>
          {/if}
        </dd>
        <dt>失败连续次数</dt>
        <dd class:bad={app.fail_streak > 0}>{app.fail_streak}</dd>
        <dt>最近运行</dt>
        <dd>{formatDate(app.last_run_at)}</dd>
        <dt>更新时间</dt>
        <dd>{formatDate(app.updated_at)}</dd>
        <dt>别名</dt>
        <dd>{listValue(app.aliases)}</dd>
        <dt>发行商</dt>
        <dd>{listValue(app.publisher_names)}</dd>
        <dt>产品名</dt>
        <dd>{listValue(app.product_names)}</dd>
        <dt>可执行文件</dt>
        <dd>{listValue(app.exe_names)}</dd>
      </dl>
    </section>

    <section class="card">
      <h2>官方域名</h2>
      {#if app.official_hosts && app.official_hosts.length > 0}
        <ul class="hosts">
          {#each app.official_hosts as host}
            <li><code>{host}</code></li>
          {/each}
        </ul>
      {:else}
        <p class="muted">暂无官方域名。</p>
      {/if}
    </section>

    <section class="card wide">
      <div class="card-head">
        <h2>覆盖配置</h2>
        <button
          class="danger"
          type="button"
          onclick={() => void deleteOverride()}
          disabled={!hasOverride || busying !== null}
        >
          {busying === "override" ? "删除中…" : "删除覆盖"}
        </button>
      </div>

      <label for="override-note">变更说明（必填）</label>
      <input
        id="override-note"
        type="text"
        bind:value={note}
        placeholder="说明为什么需要覆盖"
      />

      <JsonEditor value={overrideValue} onSave={saveOverride} saveLabel="保存覆盖" />
    </section>

    <section class="card wide">
      <h2>版本历史</h2>
      {#if history.length > 0}
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>版本</th>
                <th class="numeric">连续命中</th>
                <th>验证时间</th>
                <th>已发布</th>
              </tr>
            </thead>
            <tbody>
              {#each history as release}
                <tr>
                  <td class="version" data-label="版本">{release.version}</td>
                  <td class="numeric" data-label="连续命中">{release.consecutive_hits}</td>
                  <td data-label="验证时间">{formatDate(release.verified_at)}</td>
                  <td data-label="已发布">{release.published ? "是" : "否"}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {:else}
        <p class="muted">暂无版本历史。</p>
      {/if}
    </section>
  </div>
{:else if loading}
  <p class="muted">正在加载应用详情…</p>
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
    align-items: center;
    gap: 10px;
    margin-top: 6px;
  }

  .title-meta code {
    color: var(--muted);
    font-size: 13px;
  }

  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }

  .actions button {
    padding: 8px 16px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
  }

  .actions button:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }

  .actions button.primary {
    border-color: var(--accent);
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }

  .actions button.primary:hover {
    filter: brightness(1.05);
  }

  .actions button:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
    gap: 16px;
  }

  .card {
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .card.wide {
    grid-column: 1 / -1;
  }

  h2 {
    margin-bottom: 12px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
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

  .bad {
    color: var(--danger);
    font-weight: 600;
  }

  .hosts {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .hosts li {
    padding: 3px 10px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: #fafbfc;
    font-size: 12px;
  }

  label {
    display: block;
    margin-bottom: 6px;
    color: var(--muted);
    font-size: 13px;
  }

  #override-note {
    width: 100%;
    margin-bottom: 12px;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fff;
    outline: none;
  }

  #override-note:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .danger {
    padding: 6px 12px;
    border: 1px solid #e0a29b;
    border-radius: 8px;
    background: #fff;
    color: var(--danger);
    font-size: 13px;
  }

  .danger:hover:not(:disabled) {
    background: #fdf1f0;
  }

  .danger:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .table-wrap {
    overflow-x: auto;
  }

  table {
    width: 100%;
    border-collapse: collapse;
  }

  th,
  td {
    padding: 9px 12px;
    border-bottom: 1px solid var(--border);
    text-align: left;
  }

  th {
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
  }

  tbody tr:last-child td {
    border-bottom: none;
  }

  .numeric {
    text-align: right;
  }

  .version {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
  }

  .muted {
    margin: 0;
    color: var(--muted);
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

    .title-meta {
      flex-wrap: wrap;
    }

    .actions {
      width: 100%;
    }

    .actions button {
      flex: 1;
      min-width: 120px;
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

    .table-wrap {
      overflow: visible;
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
      padding: 6px 0;
      border-bottom: 1px solid var(--border);
    }

    tbody tr:last-child {
      border-bottom: 0;
    }

    tbody td {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 5px 0;
      border-bottom: 0;
      text-align: left;
    }

    td::before {
      content: attr(data-label);
      flex: 0 0 auto;
      color: var(--muted);
      font-size: 11.5px;
      font-weight: 600;
    }
  }
</style>
