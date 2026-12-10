<script lang="ts">
  import { onMount } from "svelte";
  import { api } from "$lib/api";

  interface FilterList {
    path_prefixes: string[];
    exe_names: string[];
    name_patterns: string[];
    version: number;
    updated_at: string | null;
  }

  let version = $state(0);
  let updatedAt = $state<string | null>(null);
  let paths = $state("");
  let exes = $state("");
  let patterns = $state("");
  let loading = $state(true);
  let saving = $state(false);
  let error = $state("");
  let message = $state("");

  function toLines(values: string[]): string {
    return values.join("\n");
  }

  function fromLines(value: string): string[] {
    return value
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
  }

  async function load() {
    loading = true;
    error = "";
    try {
      const data = await api<FilterList>("/filter-list");
      version = data.version;
      updatedAt = data.updated_at;
      paths = toLines(data.path_prefixes ?? []);
      exes = toLines(data.exe_names ?? []);
      patterns = toLines(data.name_patterns ?? []);
    } catch (err) {
      error = err instanceof Error ? err.message : "加载失败";
    } finally {
      loading = false;
    }
  }

  async function save() {
    saving = true;
    error = "";
    message = "";
    try {
      const result = await api<{ version: number }>("/filter-list", {
        method: "PUT",
        body: JSON.stringify({
          path_prefixes: fromLines(paths),
          exe_names: fromLines(exes),
          name_patterns: fromLines(patterns),
        }),
      });
      version = result.version;
      message = `过滤名单已保存，版本 v${result.version}。`;
      await load();
    } catch (err) {
      error = err instanceof Error ? err.message : "保存失败";
    } finally {
      saving = false;
    }
  }

  function formatDate(value: string | null): string {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>过滤名单 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>过滤名单</h1>
    <p class="subtitle">
      客户端扫描后过滤 Windows 内置应用，并拒绝这些应用的官网提交。每行一条。
    </p>
  </div>
  <button class="refresh" type="button" onclick={() => void load()} disabled={loading}>
    {loading ? "加载中…" : "刷新"}
  </button>
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}
{#if message}
  <p class="notice" role="status">{message}</p>
{/if}

<section class="card">
  <div class="meta">
    <span>当前版本 <strong>v{version}</strong></span>
    <span>更新时间 {formatDate(updatedAt)}</span>
  </div>

  <label>
    <span>路径前缀（安装目录，小写匹配）</span>
    <textarea rows="6" bind:value={paths} spellcheck="false"></textarea>
  </label>
  <p class="hint">例如 <code>c:\windows\</code>、<code>c:\program files\windowsapps\</code>。</p>

  <label>
    <span>可执行文件名</span>
    <textarea rows="5" bind:value={exes} spellcheck="false"></textarea>
  </label>
  <p class="hint">例如 <code>notepad.exe</code>、<code>msedge.exe</code>。</p>

  <label>
    <span>名称通配符</span>
    <textarea rows="4" bind:value={patterns} spellcheck="false"></textarea>
  </label>
  <p class="hint">使用 <code>*</code> 和 <code>?</code>，例如 <code>Windows *</code>。</p>

  <div class="actions">
    <button type="button" onclick={() => void save()} disabled={saving || loading}>
      {saving ? "保存中…" : "保存名单"}
    </button>
  </div>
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
    max-width: 760px;
  }

  .refresh {
    padding: 8px 15px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface);
    color: var(--text-soft);
    font-weight: 600;
  }

  .card {
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .meta {
    display: flex;
    flex-wrap: wrap;
    gap: 18px;
    margin-bottom: 18px;
    color: var(--muted);
    font-size: 12.5px;
  }

  label {
    display: block;
    margin-top: 16px;
  }

  label span {
    display: block;
    margin-bottom: 6px;
    font-size: 13px;
    font-weight: 600;
  }

  textarea {
    width: 100%;
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fff;
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12.5px;
    line-height: 1.7;
    resize: vertical;
    outline: none;
  }

  textarea:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .hint {
    margin: 5px 0 0;
    color: var(--muted);
    font-size: 12px;
  }

  code {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
  }

  .actions {
    margin-top: 20px;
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
</style>
