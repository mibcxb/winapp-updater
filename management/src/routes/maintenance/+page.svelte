<script lang="ts">
  import { onMount } from "svelte";
  import { api } from "$lib/api";

  interface StorageSize {
    bytes: number;
    files: number;
  }

  interface StorageStats {
    releases: StorageSize;
    current: StorageSize;
    evidence: StorageSize;
  }

  interface PendingAction {
    title: string;
    message: string;
    confirmLabel: string;
    run: () => Promise<string>;
  }

  let storage = $state<StorageStats | null>(null);
  let loading = $state(true);
  let error = $state("");
  let message = $state("");
  let busy = $state(false);
  let pending = $state<PendingAction | null>(null);

  let evidenceMode = $state<"older" | "all">("older");
  let evidenceDays = $state(30);

  let releaseKeep = $state(5);

  let jobDays = $state(30);
  let purgeDone = $state(true);
  let purgeFailed = $state(true);

  let auditDays = $state(90);

  async function loadStorage() {
    const data = await api<StorageStats>("/maintenance/storage");
    storage = data;
  }

  async function initialLoad() {
    loading = true;
    error = "";
    message = "";
    try {
      await loadStorage();
    } catch (err) {
      error = err instanceof Error ? err.message : "加载存储统计失败";
    } finally {
      loading = false;
    }
  }

  async function executePending() {
    if (!pending || busy) return;
    const action = pending;
    busy = true;
    error = "";
    message = "";
    try {
      const result = await action.run();
      pending = null;
      try {
        await loadStorage();
      } catch (err) {
        message = "";
        error = err instanceof Error ? err.message : "刷新存储统计失败";
        return;
      }
      message = result;
    } catch (err) {
      error = err instanceof Error ? err.message : "操作失败";
    } finally {
      busy = false;
    }
  }

  function handleKeydown(event: KeyboardEvent) {
    if (event.key === "Escape" && pending && !busy) {
      pending = null;
    }
  }

  function askPurgeEvidence(event: SubmitEvent) {
    event.preventDefault();
    if (busy) return;
    const all = evidenceMode === "all";
    const days = Number(evidenceDays);
    if (!all && (!Number.isInteger(days) || days < 1)) {
      error = "保留天数必须是不小于 1 的整数。";
      return;
    }
    error = "";
    pending = {
      title: all ? "清空全部证据" : "清理过期证据",
      message: all
        ? "将删除全部证据文件与记录，此操作不可恢复。"
        : `将删除 ${days} 天前的证据文件与记录，此操作不可恢复。`,
      confirmLabel: all ? "删除全部证据" : "清理证据",
      run: async () => {
        const result = await api<{ removed: number }>(
          "/maintenance/purge-evidence",
          {
            method: "POST",
            body: JSON.stringify(
              all ? { all: true } : { all: false, older_than_days: days },
            ),
          },
        );
        return `已清理 ${result.removed} 个证据文件。`;
      },
    };
  }

  function askPruneReleases(event: SubmitEvent) {
    event.preventDefault();
    if (busy) return;
    const keep = Number(releaseKeep);
    if (!Number.isInteger(keep) || keep < 1 || keep > 100) {
      error = "保留数量必须是 1 到 100 之间的整数。";
      return;
    }
    error = "";
    pending = {
      title: "清理旧版本",
      message: `将只保留最新 ${keep} 个发布版本目录（current 不受影响）。`,
      confirmLabel: "清理旧版本",
      run: async () => {
        const result = await api<{ removed: number }>(
          "/maintenance/prune-releases",
          {
            method: "POST",
            body: JSON.stringify({ keep }),
          },
        );
        return `已删除 ${result.removed} 个旧版本目录。`;
      },
    };
  }

  function askPurgeJobs(event: SubmitEvent) {
    event.preventDefault();
    if (busy) return;
    const days = Number(jobDays);
    if (!Number.isInteger(days) || days < 1) {
      error = "保留天数必须是不小于 1 的整数。";
      return;
    }
    const statuses: string[] = [];
    if (purgeDone) statuses.push("done");
    if (purgeFailed) statuses.push("failed");
    if (statuses.length === 0) {
      error = "请至少选择一种任务状态。";
      return;
    }
    error = "";
    pending = {
      title: "清理历史任务",
      message: `将删除 ${days} 天前状态为 ${statuses.join(" / ")} 的任务，并删除对应证据文件。`,
      confirmLabel: "清理任务",
      run: async () => {
        const result = await api<{ removed: number }>(
          "/maintenance/purge-jobs",
          {
            method: "POST",
            body: JSON.stringify({ older_than_days: days, statuses }),
          },
        );
        return `已删除 ${result.removed} 个历史任务。`;
      },
    };
  }

  function askPurgeAudit(event: SubmitEvent) {
    event.preventDefault();
    if (busy) return;
    const days = Number(auditDays);
    if (!Number.isInteger(days) || days < 1) {
      error = "保留天数必须是不小于 1 的整数。";
      return;
    }
    error = "";
    pending = {
      title: "清理审计日志",
      message: `将删除 ${days} 天前的审计记录，此操作不可恢复。`,
      confirmLabel: "清理审计",
      run: async () => {
        const result = await api<{ removed: number }>(
          "/maintenance/purge-audit",
          {
            method: "POST",
            body: JSON.stringify({ older_than_days: days }),
          },
        );
        return `已删除 ${result.removed} 条审计记录。`;
      },
    };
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

  onMount(() => {
    void initialLoad();
  });
</script>

<svelte:window onkeydown={handleKeydown} />

<svelte:head>
  <title>维护 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>维护</h1>
    <p class="subtitle">查看存储占用并清理证据、旧版本、历史任务和审计日志。</p>
  </div>
  <button
    class="refresh"
    type="button"
    onclick={() => void initialLoad()}
    disabled={loading || busy}
  >
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}
{#if message}
  <p class="notice" role="status">{message}</p>
{/if}

<section class="storage">
  <h2>存储占用</h2>
  {#if loading && storage === null}
    <p class="muted">正在加载存储统计…</p>
  {:else if storage}
    <div class="cards">
      <div class="card stat">
        <span class="stat-label">发布版本</span>
        <span class="stat-value">{formatBytes(storage.releases.bytes)}</span>
        <span class="muted">{storage.releases.files} 个文件</span>
      </div>
      <div class="card stat">
        <span class="stat-label">当前版本</span>
        <span class="stat-value">{formatBytes(storage.current.bytes)}</span>
        <span class="muted">{storage.current.files} 个文件</span>
      </div>
      <div class="card stat">
        <span class="stat-label">证据文件</span>
        <span class="stat-value">{formatBytes(storage.evidence.bytes)}</span>
        <span class="muted">{storage.evidence.files} 个文件</span>
      </div>
    </div>
  {:else}
    <p class="muted">暂无存储统计。</p>
  {/if}
</section>

<div class="forms">
  <section class="card">
    <h2>清理证据</h2>
    <form onsubmit={askPurgeEvidence}>
      <label class="radio">
        <input type="radio" bind:group={evidenceMode} value="older" disabled={busy} />
        仅清理超过保留天数的证据
      </label>
      {#if evidenceMode === "older"}
        <label for="evidence-days">保留天数</label>
        <input
          id="evidence-days"
          type="number"
          min="1"
          step="1"
          bind:value={evidenceDays}
          disabled={busy}
        />
      {/if}
      <label class="radio">
        <input type="radio" bind:group={evidenceMode} value="all" disabled={busy} />
        清空全部证据
      </label>
      <p class="hint">
        清理会删除证据记录与对应文件，执行前需要二次确认。
      </p>
      <button class="danger" type="submit" disabled={busy}>
        {evidenceMode === "all" ? "清空全部证据…" : "清理证据…"}
      </button>
    </form>
  </section>

  <section class="card">
    <h2>清理旧版本</h2>
    <form onsubmit={askPruneReleases}>
      <label for="release-keep">保留最新版本数（1–100）</label>
      <input
        id="release-keep"
        type="number"
        min="1"
        max="100"
        step="1"
        bind:value={releaseKeep}
        disabled={busy}
      />
      <p class="hint">只删除 releases 下的旧目录，current 永远保留。</p>
      <button class="danger" type="submit" disabled={busy}>清理旧版本…</button>
    </form>
  </section>

  <section class="card">
    <h2>清理历史任务</h2>
    <form onsubmit={askPurgeJobs}>
      <label for="job-days">保留天数（仅删除更早的任务）</label>
      <input
        id="job-days"
        type="number"
        min="1"
        step="1"
        bind:value={jobDays}
        disabled={busy}
      />
      <div class="checks">
        <label class="checkbox">
          <input type="checkbox" bind:checked={purgeDone} disabled={busy} />
          已完成（done）
        </label>
        <label class="checkbox">
          <input type="checkbox" bind:checked={purgeFailed} disabled={busy} />
          失败（failed）
        </label>
      </div>
      <p class="hint">对应任务证据文件会一并删除，排队/运行中的任务不受影响。</p>
      <button class="danger" type="submit" disabled={busy}>清理任务…</button>
    </form>
  </section>

  <section class="card">
    <h2>清理审计日志</h2>
    <form onsubmit={askPurgeAudit}>
      <label for="audit-days">保留天数</label>
      <input
        id="audit-days"
        type="number"
        min="1"
        step="1"
        bind:value={auditDays}
        disabled={busy}
      />
      <p class="hint">只删除更早的审计记录，本次操作自身仍会写入一条审计。</p>
      <button class="danger" type="submit" disabled={busy}>清理审计…</button>
    </form>
  </section>
</div>

{#if pending}
  <div class="overlay">
    <div
      class="dialog"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="confirm-title"
      aria-describedby="confirm-message"
    >
      <h2 id="confirm-title">{pending.title}</h2>
      <p id="confirm-message">{pending.message}</p>
      <p class="hint">该操作不可撤销，请确认后继续。</p>
      {#if error}
        <p class="inline-error" role="alert">{error}</p>
      {/if}
      <div class="dialog-actions">
        <button type="button" onclick={() => (pending = null)} disabled={busy}>
          取消
        </button>
        <button
          class="danger solid"
          type="button"
          onclick={() => void executePending()}
          disabled={busy}
        >
          {busy ? "执行中…" : pending.confirmLabel}
        </button>
      </div>
    </div>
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

  .storage {
    margin-bottom: 24px;
  }

  .storage > h2 {
    margin-bottom: 10px;
  }

  .cards {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px;
  }

  .card {
    padding: 18px 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .stat {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .stat-label {
    color: var(--muted);
    font-size: 13px;
  }

  .stat-value {
    font-size: 24px;
    font-weight: 700;
    line-height: 1.2;
  }

  .forms {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(300px, 100%), 1fr));
    gap: 16px;
  }

  h2 {
    margin-bottom: 12px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  form {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
  }

  label {
    color: var(--muted);
    font-size: 13px;
  }

  label.radio,
  label.checkbox {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--text);
  }

  input[type="radio"],
  input[type="checkbox"] {
    width: 15px;
    height: 15px;
    accent-color: var(--accent);
  }

  input[type="number"] {
    width: 150px;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fff;
    color: var(--text);
    outline: none;
  }

  input[type="number"]:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .checks {
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    margin: 2px 0;
  }

  .hint {
    margin: 0;
    color: var(--muted);
    font-size: 12px;
  }

  button {
    padding: 8px 16px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
    font-weight: 600;
  }

  button:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }

  button.danger {
    border-color: #e0a29b;
    color: var(--danger);
  }

  button.danger:hover:not(:disabled) {
    background: #fdf1f0;
    color: var(--danger);
  }

  button.danger.solid {
    border-color: var(--danger);
    background: var(--danger);
    color: #fff;
  }

  button.danger.solid:hover:not(:disabled) {
    background: #a93226;
    color: #fff;
  }

  button:disabled {
    opacity: 0.55;
    cursor: default;
  }

  .forms button {
    margin-top: 6px;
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

  .inline-error {
    margin: 4px 0 0;
    padding: 8px 12px;
    border: 1px solid #f0c4c0;
    border-radius: 8px;
    background: #fdf1f0;
    color: var(--danger);
    font-size: 13px;
  }

  .overlay {
    position: fixed;
    inset: 0;
    z-index: 50;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
    background: rgba(15, 23, 32, 0.45);
  }

  .dialog {
    width: min(440px, 100%);
    padding: 22px 24px;
    border-radius: 12px;
    background: var(--surface);
    box-shadow: 0 18px 48px rgba(15, 23, 32, 0.28);
  }

  .dialog h2 {
    margin-bottom: 8px;
    color: var(--text);
    font-size: 17px;
  }

  .dialog p {
    margin: 0 0 10px;
  }

  .dialog-actions {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 16px;
  }

  @media (max-width: 900px) {
    .header {
      flex-direction: column;
      gap: 12px;
    }

    .cards {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .forms {
      grid-template-columns: 1fr;
    }

    form button {
      width: 100%;
    }

    .overlay {
      padding: 12px;
    }
  }
</style>
