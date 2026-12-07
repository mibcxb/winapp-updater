<script lang="ts">
  import { onMount } from "svelte";
  import { base } from "$app/paths";
  import { api } from "$lib/api";

  interface Candidate {
    name: string;
    official_site: string;
    download_page: string | null;
    confidence: number;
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

  let items = $state<Research[]>([]);
  let loading = $state(true);
  let error = $state("");
  let message = $state("");
  let busy = $state<number | null>(null);
  let selected = $state<Record<number, number>>({});
  let notes = $state<Record<number, string>>({});
  let approvedKeys = $state<Record<number, string>>({});

  async function load() {
    loading = true;
    error = "";
    try {
      const data = await api<{ items: Research[] }>("/keyword-research");
      items = data.items;
      for (const item of items) {
        if (selected[item.id] === undefined) selected[item.id] = 0;
        if (notes[item.id] === undefined) notes[item.id] = "";
      }
    } catch (err) {
      error = err instanceof Error ? err.message : "加载关键词研究失败";
    } finally {
      loading = false;
    }
  }

  async function approve(item: Research) {
    if (busy !== null) return;
    const index = selected[item.id] ?? 0;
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
      approvedKeys[item.id] = result.key;
      message = `已采纳，应用 key：${result.key}`;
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
      message = `已忽略：${item.keyword}`;
      await load();
    } catch (err) {
      error = err instanceof Error ? err.message : "忽略失败";
    } finally {
      busy = null;
    }
  }

  onMount(load);
</script>

<section class="page-card">
  <header class="page-head">
    <div>
      <h2>关键词研究</h2>
      <p>夜间任务用 AI 分析用户搜索词，候选进入待审；采纳后才创建应用。</p>
    </div>
    <button class="btn btn-secondary" onclick={load} disabled={loading}>刷新</button>
  </header>

  {#if error}
    <div class="notice error" role="alert">{error}</div>
  {/if}
  {#if message}
    <div class="notice success" role="status">{message}</div>
  {/if}

  {#if loading}
    <div class="empty">正在加载…</div>
  {:else if items.length === 0}
    <div class="empty">暂无待审候选。夜间任务运行后，结果会出现在这里。</div>
  {:else}
    <div class="research-list">
      {#each items as item (item.id)}
        <article class="research-card">
          <header class="research-head">
            <div>
              <h3>{item.keyword}</h3>
              <p class="meta">
                决策：{item.decision}
                {#if item.reason} · {item.reason}{/if}
              </p>
            </div>
            <span class="badge">{item.status}</span>
          </header>

          {#if item.candidates.length}
            <div class="candidates">
              {#each item.candidates as candidate, index}
                <label class="candidate" class:selected={(selected[item.id] ?? 0) === index}>
                  <input
                    type="radio"
                    name={`candidate-${item.id}`}
                    checked={(selected[item.id] ?? 0) === index}
                    onchange={() => (selected[item.id] = index)}
                  />
                  <span class="candidate-body">
                    <strong>{candidate.name || item.keyword}</strong>
                    <span class="confidence">置信度 {Math.round(candidate.confidence * 100)}%</span>
                    <a href={candidate.official_site} target="_blank" rel="noreferrer">
                      {candidate.official_site}
                    </a>
                    {#if candidate.download_page}
                      <a class="download" href={candidate.download_page} target="_blank" rel="noreferrer">
                        下载页
                      </a>
                    {/if}
                    {#if candidate.reason}<span class="reason">{candidate.reason}</span>{/if}
                  </span>
                </label>
              {/each}
            </div>
          {:else}
            <div class="empty small">没有候选官网。</div>
          {/if}

          <div class="actions">
            <input
              class="note"
              bind:value={notes[item.id]}
              placeholder="备注（可选）"
            />
            {#if item.candidates.length}
              <button
                class="btn btn-primary"
                onclick={() => approve(item)}
                disabled={busy === item.id}
              >
                {busy === item.id ? "处理中…" : "采纳选中候选"}
              </button>
            {/if}
            <button
              class="btn btn-ghost"
              onclick={() => reject(item)}
              disabled={busy === item.id}
            >
              忽略
            </button>
            {#if approvedKeys[item.id]}
              <a class="app-link" href={`${base}/apps/${approvedKeys[item.id]}`}>
                查看应用 →
              </a>
            {/if}
          </div>
        </article>
      {/each}
    </div>
  {/if}
</section>

<style>
  .page-card {
    background: #fff;
    border-radius: 14px;
    padding: 24px;
    box-shadow: 0 10px 30px rgba(15, 23, 42, 0.06);
  }
  .page-head {
    display: flex;
    justify-content: space-between;
    gap: 16px;
    align-items: flex-start;
    margin-bottom: 18px;
  }
  h2 {
    margin: 0 0 6px;
    font-size: 22px;
  }
  .page-head p,
  .meta,
  .empty {
    color: #64748b;
    font-size: 13px;
  }
  .notice {
    padding: 10px 12px;
    border-radius: 8px;
    margin-bottom: 12px;
    font-size: 13px;
  }
  .notice.error {
    background: #fef2f2;
    color: #b91c1c;
  }
  .notice.success {
    background: #ecfdf5;
    color: #047857;
  }
  .research-list {
    display: grid;
    gap: 14px;
  }
  .research-card {
    border: 1px solid #e2e8f0;
    border-radius: 12px;
    padding: 16px;
  }
  .research-head {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    align-items: flex-start;
  }
  h3 {
    margin: 0 0 4px;
    font-size: 16px;
  }
  .badge {
    background: #eff6ff;
    color: #1d4ed8;
    border-radius: 999px;
    padding: 3px 8px;
    font-size: 12px;
  }
  .candidates {
    display: grid;
    gap: 8px;
    margin: 12px 0;
  }
  .candidate {
    display: flex;
    gap: 8px;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 10px;
    cursor: pointer;
  }
  .candidate.selected {
    border-color: #3b82f6;
    background: #f8fbff;
  }
  .candidate-body {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 12px;
    align-items: baseline;
    font-size: 13px;
  }
  .candidate-body a {
    color: #2563eb;
    text-decoration: none;
  }
  .confidence,
  .reason {
    color: #64748b;
    font-size: 12px;
  }
  .actions {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
    margin-top: 10px;
  }
  .note {
    flex: 1;
    min-width: 180px;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 8px 10px;
  }
  .btn {
    border: 0;
    border-radius: 8px;
    padding: 8px 12px;
    cursor: pointer;
    font-size: 13px;
  }
  .btn-primary {
    background: #2563eb;
    color: #fff;
  }
  .btn-secondary {
    background: #fff;
    border: 1px solid #cbd5e1;
    color: #334155;
  }
  .btn-ghost {
    background: transparent;
    color: #64748b;
  }
  .btn:disabled {
    opacity: 0.6;
    cursor: default;
  }
  .app-link {
    color: #2563eb;
    font-size: 13px;
    text-decoration: none;
  }
  .empty {
    padding: 24px;
    text-align: center;
  }
  .empty.small {
    padding: 8px;
    text-align: left;
  }
</style>
