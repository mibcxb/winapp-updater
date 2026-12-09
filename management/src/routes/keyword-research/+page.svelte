<script lang="ts">
  import { onMount } from "svelte";
  import { base } from "$app/paths";
  import { api } from "$lib/api";

  interface Candidate {
    name: string;
    official_site: string;
    download_page: string | null;
    confidence: number;
    signals?: string[];
    reason: string;
  }

  interface Research {
    id: number;
    keyword: string;
    normalized: string;
    decision: string;
    reason: string;
    queries: string[];
    candidates: Candidate[];
    status: string;
    note: string;
    created_at: string;
  }

  const filters = [
    { value: "pending_review", label: "待审核" },
    { value: "approved", label: "已采纳" },
    { value: "rejected", label: "已忽略" },
    { value: "all", label: "全部" },
  ];

  const statusLabels: Record<string, string> = {
    pending_review: "待审核",
    approved: "已采纳",
    rejected: "已忽略",
  };

  const decisionLabels: Record<string, string> = {
    search: "已找到候选",
    no_match: "未找到匹配",
    noise: "非应用词",
  };

  let items = $state<Research[]>([]);
  let loading = $state(true);
  let error = $state("");
  let message = $state("");
  let busy = $state<number | null>(null);
  let selected = $state<Record<number, number>>({});
  let notes = $state<Record<number, string>>({});
  let filter = $state("pending_review");
  let pendingTotal = $state(0);

  const candidateCount = $derived(
    items.reduce((sum, item) => sum + item.candidates.length, 0),
  );
  const averageConfidence = $derived.by(() => {
    const values = items.flatMap((item) =>
      item.candidates.map((candidate) => candidate.confidence),
    );
    if (values.length === 0) return 0;
    return Math.round((values.reduce((sum, value) => sum + value, 0) / values.length) * 100);
  });

  async function load() {
    loading = true;
    error = "";
    try {
      const query = filter === "all" ? "" : `?status=${encodeURIComponent(filter)}`;
      const [data, pending] = await Promise.all([
        api<{ items: Research[] }>(`/keyword-research${query}`),
        filter === "pending_review"
          ? Promise.resolve(null)
          : api<{ items: Research[] }>("/keyword-research?status=pending_review"),
      ]);
      items = data.items;
      pendingTotal = pending ? pending.items.length : items.length;
      for (const item of items) {
        if (selected[item.id] === undefined) {
          const first = item.candidates[0];
          selected[item.id] =
            first && first.confidence >= 0.5 ? 0 : -1;
        }
        if (notes[item.id] === undefined) notes[item.id] = item.note ?? "";
      }
    } catch (err) {
      error = err instanceof Error ? err.message : "加载关键词研究失败";
    } finally {
      loading = false;
    }
  }

  function changeFilter(value: string) {
    filter = value;
    message = "";
    void load();
  }

  async function approve(item: Research) {
    if (busy !== null) return;
    const index = selected[item.id] ?? -1;
    if (index < 0) {
      error = "请先手动选择一个候选官网。";
      return;
    }
    busy = item.id;
    error = "";
    message = "";
    try {
      const result = await api<{ key: string }>(
        `/keyword-research/${item.id}/approve`,
        {
          method: "POST",
          body: JSON.stringify({
            candidate_index: index,
            note: notes[item.id] ?? "",
          }),
        },
      );
      message = `已采纳「${item.keyword}」，应用 key：${result.key}`;
      await load();
    } catch (err) {
      error = err instanceof Error ? err.message : "采纳失败";
    } finally {
      busy = null;
    }
  }

  async function reject(item: Research) {
    if (busy !== null) return;
    busy = item.id;
    error = "";
    message = "";
    try {
      await api(`/keyword-research/${item.id}/reject`, {
        method: "POST",
        body: JSON.stringify({ note: notes[item.id] ?? "" }),
      });
      message = `已忽略「${item.keyword}」`;
      await load();
    } catch (err) {
      error = err instanceof Error ? err.message : "忽略失败";
    } finally {
      busy = null;
    }
  }

  function host(url: string): string {
    try {
      return new URL(url).hostname.replace(/^www\./, "");
    } catch {
      return url;
    }
  }

  function confidenceTone(value: number): string {
    if (value >= 0.8) return "high";
    if (value >= 0.55) return "mid";
    return "low";
  }

  function formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  onMount(load);
</script>

<svelte:head>
  <title>关键词研究 · 管理台</title>
</svelte:head>

<header class="page-head">
  <div>
    <p class="eyebrow">Keyword research</p>
    <h1>关键词研究</h1>
    <p class="subtitle">夜间任务用 AI 分析用户搜索词，候选进入待审；采纳后才创建应用。</p>
  </div>
  <button class="btn-refresh" type="button" onclick={() => void load()} disabled={loading}>
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
      <path d="M20 11a8 8 0 1 0-2.3 6.1" />
      <path d="M20 5v6h-6" />
    </svg>
    {loading ? "加载中…" : "刷新"}
  </button>
</header>

<section class="summary" aria-label="研究概况">
  <div class="summary-item">
    <span class="summary-label">当前视图</span>
    <strong class="summary-value">{items.length}</strong>
    <span class="summary-foot">条研究记录</span>
  </div>
  <div class="summary-item">
    <span class="summary-label">待审核</span>
    <strong class="summary-value">{pendingTotal}</strong>
    <span class="summary-foot">条等待人工决策</span>
  </div>
  <div class="summary-item">
    <span class="summary-label">候选官网</span>
    <strong class="summary-value">{candidateCount}</strong>
    <span class="summary-foot">个可采纳条目</span>
  </div>
  <div class="summary-item">
    <span class="summary-label">平均置信度</span>
    <strong class="summary-value">{averageConfidence}%</strong>
    <span class="summary-foot">AI 候选匹配度</span>
  </div>
</section>

<div class="toolbar">
  <div class="tabs" role="tablist" aria-label="按状态筛选">
    {#each filters as item}
      <button
        class="tab"
        class:active={filter === item.value}
        type="button"
        role="tab"
        aria-selected={filter === item.value}
        onclick={() => changeFilter(item.value)}
      >
        {item.label}
      </button>
    {/each}
  </div>
  <span class="toolbar-note">仅待审核记录可以采纳或忽略</span>
</div>

{#if error}
  <div class="notice error" role="alert">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7.5v5.5M12 16.5h.01" />
    </svg>
    {error}
  </div>
{/if}
{#if message}
  <div class="notice success" role="status">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
      <path d="M5 12.5l4 4L19 7" />
    </svg>
    {message}
  </div>
{/if}

{#if loading}
  <div class="loading-list" aria-live="polite">
    <span class="skeleton"></span>
    <span class="skeleton"></span>
  </div>
{:else if items.length === 0}
  <div class="empty-state">
    <span class="empty-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
        <path d="M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Z" />
        <path d="M15.2 15.2 21 21" />
      </svg>
    </span>
    <h2>{filter === "pending_review" ? "暂无待审候选" : "没有符合条件的记录"}</h2>
    <p>
      {filter === "pending_review"
        ? "夜间任务运行后，通过验证的候选会出现在这里，等待人工采纳。"
        : "切换上方视图查看其他状态的研究记录。"}
    </p>
  </div>
{:else}
  <div class="research-list">
    {#each items as item (item.id)}
      <article class="research-card" class:pending={item.status === "pending_review"}>
        <header class="research-head">
          <div class="keyword-block">
            <div class="keyword-line">
              <h2>{item.keyword}</h2>
              <span class="decision">{decisionLabels[item.decision] ?? item.decision}</span>
            </div>
            <p class="meta">
              {formatDate(item.created_at)}
              {#if item.reason}<span class="sep">·</span>{item.reason}{/if}
            </p>
          </div>
          <span class="status-badge" class:pending={item.status === "pending_review"} class:approved={item.status === "approved"} class:rejected={item.status === "rejected"}>
            {statusLabels[item.status] ?? item.status}
          </span>
        </header>

        {#if item.candidates.length}
          <div class="candidates" role="radiogroup" aria-label={`${item.keyword} 的候选官网`}>
            {#each item.candidates as candidate, index}
              {@const active = (selected[item.id] ?? -1) === index}
              <label class="candidate" class:selected={active} class:disabled={item.status !== "pending_review"}>
                <input
                  class="radio-input"
                  type="radio"
                  name={`candidate-${item.id}`}
                  checked={active}
                  disabled={item.status !== "pending_review"}
                  onchange={() => (selected[item.id] = index)}
                />
                <span class="radio-dot" aria-hidden="true"></span>
                <span class="candidate-body">
                  <span class="candidate-top">
                    <strong>{candidate.name || item.keyword}</strong>
                    <span class={`confidence ${confidenceTone(candidate.confidence)}`}>
                      {Math.round(candidate.confidence * 100)}%
                    </span>
                  </span>
                  <span class="confidence-track" aria-hidden="true">
                    <span
                      class={`confidence-fill ${confidenceTone(candidate.confidence)}`}
                      style={`width: ${Math.min(100, Math.round(candidate.confidence * 100))}%`}
                    ></span>
                  </span>
                  <span class="candidate-links">
                    <a href={candidate.official_site} target="_blank" rel="noreferrer">
                      {host(candidate.official_site)}
                    </a>
                    {#if candidate.download_page}
                      <a class="download" href={candidate.download_page} target="_blank" rel="noreferrer">
                        下载页
                      </a>
                    {/if}
                  </span>
                  {#if candidate.signals?.length}
                    <span class="signals">
                      {#each candidate.signals as signal}
                        <span class="signal">{signal}</span>
                      {/each}
                    </span>
                  {/if}
                  {#if candidate.reason}<span class="reason">{candidate.reason}</span>{/if}
                </span>
              </label>
            {/each}
          </div>
        {:else}
          <div class="empty-candidates">没有候选官网。</div>
        {/if}

        {#if item.status === "pending_review"}
          <div class="actions">
            <input
              class="note"
              bind:value={notes[item.id]}
              placeholder="备注（可选，会写入审计）"
              aria-label={`${item.keyword} 的审核备注`}
            />
            {#if item.candidates.length && (selected[item.id] ?? -1) < 0}
              <span class="select-hint">置信度较低，请手动选择候选</span>
            {/if}
            {#if item.candidates.length}
              <button
                class="btn btn-primary"
                type="button"
                onclick={() => approve(item)}
                disabled={busy === item.id || (selected[item.id] ?? -1) < 0}
              >
                {busy === item.id ? "处理中…" : "采纳选中候选"}
              </button>
            {/if}
            <button
              class="btn btn-ghost"
              type="button"
              onclick={() => reject(item)}
              disabled={busy === item.id}
            >
              忽略
            </button>
          </div>
        {:else}
          <footer class="decision-foot">
            {#if item.note}<span>备注：{item.note}</span>{/if}
            {#if item.status === "approved"}
              <a class="app-link" href={`${base}/apps`}>前往收录查看 →</a>
            {:else}
              <span>该记录已关闭</span>
            {/if}
          </footer>
        {/if}
      </article>
    {/each}
  </div>
{/if}

<style>
  .page-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 22px;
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
  }

  .subtitle {
    margin: 6px 0 0;
    color: var(--muted);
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

  .summary {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }

  .summary-item {
    display: flex;
    flex-direction: column;
    gap: 3px;
    padding: 14px 16px;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: var(--surface);
    box-shadow: var(--shadow-xs);
  }

  .summary-label {
    color: var(--muted);
    font-size: 11px;
    font-weight: 600;
  }

  .summary-value {
    font-size: 23px;
    font-weight: 700;
    line-height: 1.2;
    letter-spacing: -0.02em;
  }

  .summary-foot {
    color: var(--muted);
    font-size: 11px;
  }

  .toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 14px;
  }

  .tabs {
    display: inline-flex;
    gap: 3px;
    padding: 3px;
    border: 1px solid var(--border);
    border-radius: 11px;
    background: var(--surface-2);
  }

  .tab {
    padding: 6px 13px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
    font-size: 12.5px;
    font-weight: 600;
  }

  .tab:hover:not(.active) {
    color: var(--text);
  }

  .tab.active {
    background: var(--surface);
    box-shadow: var(--shadow-xs);
    color: var(--accent);
  }

  .toolbar-note {
    color: var(--muted);
    font-size: 11.5px;
  }

  .notice {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    margin: 0 0 14px;
    padding: 10px 13px;
    border: 1px solid transparent;
    border-radius: 11px;
    font-size: 13px;
  }

  .notice svg {
    width: 16px;
    height: 16px;
    flex: 0 0 auto;
    margin-top: 2px;
  }

  .notice.error {
    border-color: #f0c4c0;
    background: var(--danger-soft);
    color: var(--danger);
  }

  .notice.success {
    border-color: #b7e1c8;
    background: var(--success-soft);
    color: var(--success);
  }

  .loading-list {
    display: grid;
    gap: 12px;
  }

  .skeleton {
    height: 180px;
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

  .empty-state {
    display: grid;
    justify-items: center;
    gap: 8px;
    padding: 54px 24px;
    border: 1px dashed var(--border-strong);
    border-radius: var(--radius);
    background: rgba(255, 255, 255, 0.6);
    text-align: center;
  }

  .empty-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 44px;
    height: 44px;
    border-radius: 13px;
    background: var(--accent-soft);
    color: var(--accent);
  }

  .empty-icon svg {
    width: 23px;
    height: 23px;
  }

  .empty-state h2 {
    font-size: 15px;
  }

  .empty-state p {
    max-width: 380px;
    margin: 0;
    color: var(--muted);
    font-size: 12.5px;
    line-height: 1.7;
  }

  .research-list {
    display: grid;
    gap: 14px;
  }

  .research-card {
    padding: 18px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .research-card.pending {
    border-color: #cddcfb;
  }

  .research-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 14px;
  }

  .keyword-block {
    min-width: 0;
  }

  .keyword-line {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }

  h2 {
    font-size: 17px;
    font-weight: 650;
  }

  .decision {
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 10.5px;
    font-weight: 600;
  }

  .meta {
    margin: 4px 0 0;
    color: var(--muted);
    font-size: 12px;
    line-height: 1.6;
  }

  .sep {
    margin: 0 5px;
  }

  .status-badge {
    flex: 0 0 auto;
    padding: 3px 9px;
    border-radius: 999px;
    background: var(--surface-3);
    color: var(--muted);
    font-size: 11px;
    font-weight: 600;
  }

  .status-badge.pending {
    background: var(--accent-soft);
    color: var(--accent);
  }

  .status-badge.approved {
    background: var(--success-soft);
    color: var(--success);
  }

  .status-badge.rejected {
    background: var(--danger-soft);
    color: var(--danger);
  }

  .candidates {
    display: grid;
    gap: 8px;
    margin: 14px 0;
  }

  .candidate {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    padding: 11px 12px;
    border: 1px solid var(--border);
    border-radius: 11px;
    background: var(--surface-2);
    cursor: pointer;
    transition:
      border-color 0.16s ease,
      background 0.16s ease,
      box-shadow 0.16s ease;
  }

  .candidate:hover:not(.disabled) {
    border-color: #b9cdf0;
    background: var(--surface);
  }

  .candidate.selected {
    border-color: #7da7ee;
    background: #f7faff;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.08);
  }

  .candidate.disabled {
    cursor: default;
    opacity: 0.82;
  }

  .radio-input {
    position: absolute;
    width: 1px;
    height: 1px;
    opacity: 0;
  }

  .radio-dot {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    flex: 0 0 auto;
    margin-top: 2px;
    border: 1.5px solid #b8c5d9;
    border-radius: 50%;
    background: #fff;
  }

  .candidate.selected .radio-dot {
    border-color: var(--accent);
  }

  .candidate.selected .radio-dot::after {
    content: "";
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
  }

  .radio-input:focus-visible + .radio-dot {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }

  .candidate-body {
    display: grid;
    gap: 5px;
    min-width: 0;
    flex: 1;
    font-size: 12.5px;
  }

  .candidate-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }

  .candidate-top strong {
    overflow: hidden;
    font-size: 13px;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .confidence {
    flex: 0 0 auto;
    font-size: 11.5px;
    font-weight: 700;
  }

  .confidence.high {
    color: var(--success);
  }

  .confidence.mid {
    color: var(--warning);
  }

  .confidence.low {
    color: var(--muted);
  }

  .confidence-track {
    height: 4px;
    max-width: 260px;
    overflow: hidden;
    border-radius: 999px;
    background: var(--surface-3);
  }

  .confidence-fill {
    display: block;
    height: 100%;
    border-radius: 999px;
    background: var(--muted);
  }

  .confidence-fill.high {
    background: #10b981;
  }

  .confidence-fill.mid {
    background: #f59e0b;
  }

  .candidate-links {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    color: var(--muted);
  }

  .candidate-links a {
    color: var(--accent);
    font-size: 12px;
    text-decoration: none;
  }

  .candidate-links a:hover {
    text-decoration: underline;
  }

  .signals {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
  }

  .signal {
    padding: 1px 7px;
    border: 1px solid #c9dcfb;
    border-radius: 999px;
    background: var(--accent-soft);
    color: var(--accent);
    font-size: 10.5px;
    font-weight: 600;
  }

  .select-hint {
    color: var(--warning);
    font-size: 11.5px;
  }

  .reason {
    color: var(--muted);
    font-size: 11.5px;
    line-height: 1.55;
  }

  .empty-candidates {
    margin: 14px 0;
    padding: 16px;
    border: 1px dashed var(--border);
    border-radius: 10px;
    color: var(--muted);
    font-size: 12.5px;
    text-align: center;
  }

  .actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
  }

  .note {
    flex: 1;
    min-width: 200px;
    padding: 8px 11px;
    border: 1px solid var(--border-strong);
    border-radius: 9px;
    background: var(--surface-2);
    outline: none;
  }

  .note:focus {
    border-color: var(--accent);
    background: var(--surface);
    box-shadow: var(--focus-ring);
  }

  .btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 8px 13px;
    border: 1px solid transparent;
    border-radius: 9px;
    font-size: 12.5px;
    font-weight: 600;
  }

  .btn-primary {
    background: var(--accent);
    color: #fff;
    box-shadow: 0 8px 18px -12px rgba(37, 99, 235, 0.9);
  }

  .btn-primary:hover:not(:disabled) {
    background: var(--accent-strong);
  }

  .btn-ghost {
    border-color: var(--border);
    background: var(--surface);
    color: var(--muted);
  }

  .btn-ghost:hover:not(:disabled) {
    border-color: #e0a29b;
    color: var(--danger);
  }

  .btn:disabled {
    opacity: 0.6;
  }

  .decision-foot {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
    color: var(--muted);
    font-size: 12px;
  }

  .app-link {
    margin-left: auto;
    color: var(--accent);
    font-weight: 600;
    text-decoration: none;
  }

  .app-link:hover {
    text-decoration: underline;
  }

  @media (max-width: 900px) {
    .summary {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }

  @media (max-width: 620px) {
    .summary {
      grid-template-columns: 1fr;
    }

    .page-head {
      flex-direction: column;
    }

    .toolbar {
      align-items: flex-start;
      flex-direction: column;
    }

    .tabs {
      width: 100%;
      overflow-x: auto;
    }

    .tab {
      flex: 1;
      white-space: nowrap;
    }

    .research-card {
      padding: 14px;
    }

    .actions .btn {
      flex: 1;
    }

    .note {
      flex-basis: 100%;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .skeleton {
      animation: none;
    }
  }
</style>
